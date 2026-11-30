# -*- coding: utf-8 -*-
"""
system_routes.py – 시스템 상태, 큐, 정보 조회 라우터
"""
import os
import re
import time
import datetime
from flask import Blueprint, request, jsonify, session
from api.helpers.route_helpers import error_response
from api.auth import admin_required, login_required, verify_webhook_token, webhook_token_required
from flask import render_template
from urllib.request import Request, urlopen
from services.plugin_service import PluginService
from services.settings_service import SettingsService
import database

system_bp = Blueprint('system', __name__)

_LIB_NAME_MEM_CACHE = {}


def _elapsed_seconds_from_server_timestamp(value):
    """서버/DB가 기록한 타임스탬프와 같은 시간대 기준으로 경과 초를 계산합니다."""
    if value is None:
        return None
    try:
        if isinstance(value, datetime.datetime):
            started_at = value
        else:
            raw = str(value).strip()
            if raw.endswith('Z'):
                raw = raw[:-1] + '+00:00'
            started_at = datetime.datetime.fromisoformat(raw)
        now = datetime.datetime.now(started_at.tzinfo) if started_at.tzinfo else datetime.datetime.now()
        return max(0, int((now - started_at).total_seconds()))
    except (TypeError, ValueError, OverflowError):
        return None

def get_library_name(db_type, lib_id):
    """라이브러리 ID에 대치되는 실제 카테고리(라이브러리) 명칭을 메모리 캐시에서 즉시 조회합니다 (DB Lock 예방)."""
    if not lib_id:
        return None
    cache_key = f"{db_type}:{lib_id}"
    if cache_key in _LIB_NAME_MEM_CACHE:
        return _LIB_NAME_MEM_CACHE[cache_key]

    try:
        from repositories.category_repository import CategoryRepository
        lib = CategoryRepository.get_library_by_id(db_type, lib_id)
        if lib:
            name = lib.get('name')
            _LIB_NAME_MEM_CACHE[cache_key] = name
            return name
    except Exception:
        pass
    return None


@system_bp.route('/api/notifications/seen', methods=['POST'])
@login_required
def mark_notifications_seen():
    """알림센터를 연 시각을 기록한다 (이 시각 이후에 바뀐 항목만 '새 알림'으로 표시)."""
    try:
        from services.notification_service import mark_seen
        seen_ms = mark_seen(session.get('user_id'))
        return jsonify({'success': True, 'seen_ms': seen_ms})
    except Exception as e:
        return error_response(e)


@system_bp.route('/api/notifications/clear', methods=['POST'])
@login_required
def clear_notifications():
    """[지우기]: 최근 완료는 이 사용자에게서 숨기고, 관리자면 참고 문제 카드를 일괄 '알고 있음' 처리한다."""
    try:
        from services.notification_service import clear_notifications as clear
        result = clear(session.get('user_id'), session.get('role') == 'admin')
        return jsonify({'success': True, **result})
    except Exception as e:
        return error_response(e)


@system_bp.route('/api/notifications/clear/undo', methods=['POST'])
@login_required
def undo_clear_notifications():
    """[지우기] 되돌리기 (토스트 버튼): 직전 cleared_ms 복원 + 그때 음소거한 카드 해제(관리자만)."""
    data = request.get_json(silent=True) or {}
    try:
        previous = int(data.get('previous_cleared_ms') or 0)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'invalid previous_cleared_ms'}), 400
    keys = data.get('muted_group_keys') or []
    if not isinstance(keys, list):
        return jsonify({'success': False, 'error': 'invalid muted_group_keys'}), 400
    try:
        from services.notification_service import undo_clear
        result = undo_clear(session.get('user_id'), session.get('role') == 'admin', previous, keys)
        return jsonify({'success': True, **result})
    except Exception as e:
        return error_response(e)


@system_bp.route('/health', methods=['GET'])
def health():
    return jsonify({
        'status': 'healthy',
        'service': 'BookOasis'
    })

@system_bp.route('/', methods=['GET'])
@system_bp.route('/media-library', methods=['GET'])
@login_required
def index():
    settings = {}
    view_log_enabled = os.environ.get('VIEW_LOG', 'false').lower() == 'true'
    # 템플릿 변수명은 그대로 두되, 실제로는 구글 드라이브 링크 기능(클로즈 베타) 노출 여부다.
    from utils.drive_helper import gdrive_link_beta_enabled
    develop_mode = gdrive_link_beta_enabled()

    # 홈 대시보드 "플러그인 배치 모드"가 켜진 사용자는, 코어 3섹션이 기본 배치로 먼저
    # 그려졌다가 JS가 뒤늦게 재배치/카드 삽입을 하면서 눈에 띄는 리플로우가 생겼었다.
    # 최초 페이지 로드 시점의 세션은 어차피 'general'(기본 랜딩)인 경우가 대부분이므로,
    # 서버가 이 시점에 이미 최종 순서로 HTML을 그려서 그 문제를 근본적으로 없앤다.
    # localStorage에 저장된 마지막 세션 타입(성인/오디오북 등)은 서버가 알 수 없으므로
    # 그 경우엔 static/js/dashboard.js가 기존처럼 클라이언트에서 재조회/재배치한다
    # (services/home_dashboard_service.py 참고 - 두 경로가 같은 함수를 공유해 순서가 어긋나지 않음).
    try:
        from services.home_dashboard_service import HomeDashboardService
        home_layout = HomeDashboardService.get_layout(session.get('user_id'), 'general', role=session.get('role'))
    except Exception as e:
        print(f"[Index] Failed to compute the initial home dashboard layout, falling back to the classic layout: {e}")
        home_layout = {'mode': 'classic', 'widgets': [], 'catalog': []}

    return render_template(
        'index.html', active_page='media_library', settings=settings,
        view_log_enabled=view_log_enabled, develop_mode=develop_mode, home_layout=home_layout,
        menu_has_categories=_menu_has_categories(),
    )


def _menu_has_categories():
    """오디오북·영상 탭을 띄울지: 일반 사용자는 볼 수 있는 카테고리가 하나라도 있어야 한다.
    메뉴 스위치(has_*_access)가 켜져 있어도 카테고리 권한이 0개면 빈 탭만 보였다.
    관리자는 항상 보인다. 조회가 실패하면 탭을 숨기지 않는다(목록 API가 권한을 따로 확인한다)."""
    result = {'audiobook': True, 'video': True}
    if session.get('role') == 'admin':
        return result
    user_id = session.get('user_id')
    from repositories.category_repository import CategoryRepository
    for db_type in result:
        try:
            result[db_type] = bool(CategoryRepository.get_libraries_by_user_permissions(db_type, user_id))
        except Exception as e:
            print(f"[Index] Failed to count {db_type} categories for user {user_id}, keeping the tab: {e}")
    return result

@system_bp.route('/api/system/status', methods=['GET'])
@login_required
def get_system_status():
    """현재 백그라운드 스캔 상태를 메모리 기반으로 조회합니다."""
    db_type = request.args.get('type', 'general')
    try:
        # 1. DB 튜닝 중 여부 (메모리 플래그)
        tuning_active = database.is_db_tuning(db_type)
        from services.scanner_queue import scanner_queue
        status = scanner_queue.get_queue_status()
        if status.get('running'):
            running = status['running']
            running['elapsed_seconds'] = _elapsed_seconds_from_server_timestamp(
                running.get('started_at') or running.get('enqueued_at')
            )

        running_tasks = []
        has_running = False
        has_pending = False
        is_active = False

        running = status.get('running')
        if running:
            has_running = True
            is_active = True
            task_type = running.get('type')
            kwargs = running.get('kwargs', {})
            db_t = kwargs.get('db_type', db_type)
            lib_id = kwargs.get('library_id')
            
            # 라이브러리 ID를 실제 명칭으로 치환
            lib_name = get_library_name(db_t, lib_id)
            target_disp = lib_name if lib_name else f"Library {lib_id}"
            
            if task_type == 'library_scan':
                running_tasks.append(f"[{target_disp} ({db_t})] 카테고리 도서 자동 스캔 동기화 진행 중...")
            elif task_type == 'cover_scan':
                running_tasks.append(f"[{target_disp} ({db_t})] 표지 전용 스캔 진행 중...")
            elif task_type == 'lazy_scan':
                running_tasks.append("[전체 시스템] Lazy Scanner 실행 중...")
            elif task_type == 'batch_book_scan':
                selected_count = len(kwargs.get('book_ids') or [])
                running_tasks.append(f"[선택 도서 {selected_count}권] 메타데이터/표지 스캔 진행 중...")
            else:
                running_tasks.append("백그라운드 작업 진행 중...")

        pending = status.get('pending', [])
        if pending:
            has_pending = True
            running_tasks.append(f"스캔 대기열: {len(pending)}건")
        
        if tuning_active:
            is_active = True
            running_tasks.append("데이터베이스 파일 물리 파편화 압축 정리 및 인덱스 정밀 튜닝 실행 중...")

        # 실행 중인 스캔 태스크, 대기열(pending) 태스크, DB 튜닝 작업 중 하나라도 존재하면 활성화
        is_active = bool(has_running or has_pending or tuning_active)

        def _add_library_name(task):
            if not task:
                return task
            kwargs = task.get('kwargs', {})
            task_db_type = kwargs.get('db_type', db_type)
            library_id = kwargs.get('library_id')
            if library_id is not None:
                library_name = get_library_name(task_db_type, library_id)
                if library_name:
                    task['library_name'] = library_name
            elif task.get('type') == 'lazy_scan':
                task['library_name'] = '전체 시스템'
            return task

        if status.get('running'):
            _add_library_name(status['running'])
        for pending_task in status.get('pending', []):
            _add_library_name(pending_task)
        for recent_task in status.get('recent_book_scans', []):
            _add_library_name(recent_task)

        # 듣기 서버 미리 만들기 (스캔과 별개라 is_active에는 넣지 않는다 — 카테고리 스피너·목록 새로고침과 무관)
        tts_pregen = []
        try:
            from services.tts_pregen_service import activity_for
            from api.auth import check_adult_permission
            tts_pregen = activity_for(session.get('user_id'), session.get('role') == 'admin', check_adult_permission('adult'))
        except Exception as e:
            print(f"[System Status] tts pregen activity skipped: {e}")

        # 계속 실패 중인 백그라운드 작업(예: 시리즈 목록 갱신) - 관리자에게만 조용히 노출
        system_warnings = []
        if session.get('role') == 'admin':
            from services.system_health_service import SystemHealthService
            system_warnings = SystemHealthService.get_active_warnings()

        # 알림센터 공통 항목 (스캔·문제·시스템은 관리자만, 음성 미리 만들기는 요청자 본인 + 관리자).
        # 위 개별 필드(tasks/tts_pregen/system_warnings/raw_status)는 전환 기간 동안 그대로 유지한다.
        notifications = []
        try:
            from services.notification_service import build_notifications
            notifications = build_notifications(
                user_id=session.get('user_id'),
                is_admin=session.get('role') == 'admin',
                status=status,
                pregen=tts_pregen,
                system_warnings=system_warnings,
                tuning_db_type=db_type if tuning_active else None,
                library_name=get_library_name,
                elapsed_seconds=_elapsed_seconds_from_server_timestamp,
            )
        except Exception as e:
            print(f"[System Status] notifications skipped: {e}")

        response = jsonify({
            'success': True,
            'is_active': is_active,
            'tasks': running_tasks,
            'tts_pregen': tts_pregen,
            'system_warnings': system_warnings,
            'notifications': notifications,
            'raw_status': status,
            'has_running': has_running,
            'has_pending': has_pending,
            'pending_count': len(pending)
        })
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
        return response
    except Exception as e:
        return error_response(e)

@system_bp.route('/api/system/db-pool-status', methods=['GET'])
@admin_required
def get_db_pool_status():
    """DB 커넥션 풀의 allocated/idle/in_use 스냅샷을 db_type별로 조회합니다.
    스캔 중에만 로그로 찍히던 [DB-Pool] 정보(tools/scanner/engine.py)를 평상시에도
    확인할 수 있게 하는 진단용 엔드포인트 - allocated가 idle/in_use 합보다 계속 커지며
    내려오지 않는다면 커넥션 반납 누수를 의심할 수 있다."""
    try:
        pools = {}
        for db_type in ('general', 'adult', 'audiobook', 'video'):
            pools[db_type] = database.get_pool_stats(db_type)
        return jsonify({'success': True, 'pools': pools})
    except Exception as e:
        return error_response(e)

@system_bp.route('/api/media/system/queue', methods=['GET'])
@admin_required
def get_system_queue_status():
    """현재 스캐너 대기열의 상태를 조회합니다."""
    try:
        from services.scanner_queue import scanner_queue
        status = scanner_queue.get_queue_status()
        
        # 라이브러리 명칭 DB 룩업 보완
        def _enhance_task(task):
            if not task:
                return task
            if task['type'] in ('library_scan', 'cover_scan'):
                db_type = task['kwargs'].get('db_type', 'general')
                lib_id = task['kwargs'].get('library_id')
                lib_name = get_library_name(db_type, lib_id)
                task['library_name'] = f"{lib_name} ({db_type})" if lib_name else f"Library {lib_id} ({db_type})"
            elif task['type'] == 'lazy_scan':
                task['library_name'] = "전체 시스템 (Lazy Scanner)"
            elif task['type'] == 'batch_book_scan':
                kwargs = task.get('kwargs', {})
                db_type = kwargs.get('db_type', 'general')
                library_id = kwargs.get('library_id')
                if library_id is not None:
                    library_name = get_library_name(db_type, library_id)
                    task['library_name'] = f"{library_name} ({db_type})" if library_name else f"Library {library_id} ({db_type})"
                else:
                    task['library_name'] = f"선택 도서 {len(kwargs.get('book_ids') or [])}권"
            return task
        
        if status['running']:
            status['running'] = _enhance_task(status['running'])
        
        enhanced_pending = []
        for t in status['pending']:
            enhanced_pending.append(_enhance_task(t))
        status['pending'] = enhanced_pending

        response = jsonify({'success': True, 'queue': status})
        response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
        response.headers['Pragma'] = 'no-cache'
        response.headers['Expires'] = '0'
        return response
    except Exception as e:
        return error_response(e)

@system_bp.route('/api/media/system/queue/clear', methods=['POST'])
@admin_required
def clear_system_queue():
    """스캐너 대기열을 일괄 삭제합니다."""
    try:
        from services.scanner_queue import scanner_queue
        count = scanner_queue.clear_queue()
        return jsonify({'success': True, 'message': f'대기열 {count}건이 삭제되었습니다.'})
    except Exception as e:
        return error_response(e)

@system_bp.route('/api/media/system/queue/cancel', methods=['POST'])
@admin_required
def cancel_system_queue_task():
    """대기열에 있는 특정 스캐너 작업 1건을 취소합니다."""
    task_id = request.args.get('task_id') or request.form.get('task_id')
    if not task_id:
        return jsonify({'success': False, 'error': 'task_id가 필요합니다.'}), 400

    try:
        from services.scanner_queue import scanner_queue
        removed = scanner_queue.cancel_pending_task(task_id)
        if removed:
            return jsonify({'success': True, 'message': '대기열 작업이 취소되었습니다.'})

        # 대기열(pending/exit_pending)에 없다면 현재 실행 중인 작업일 수 있으므로
        # 취소 요청 플래그를 설정한다. 워커가 폴링 중 이를 감지해 안전 중단한다.
        cancelling = scanner_queue.cancel_running_task(task_id)
        if cancelling:
            return jsonify({'success': True, 'message': '실행 중인 작업에 중지를 요청했습니다. 잠시 후 안전하게 종료됩니다.'})

        return jsonify({'success': False, 'error': '대기열에서 작업을 찾지 못했습니다.'}), 404
    except Exception as e:
        return error_response(e)

_GITHUB_VERSION_URL = 'https://raw.githubusercontent.com/leeyj/BookOasis_stable/main/VERSION'
# 헤더 업데이트 배지가 페이지를 열 때마다 GitHub을 부르지 않도록 결과를 메모리에 둔다.
# 실패도 짧게 캐시해 GitHub이 막힌 환경(오프라인/방화벽)에서 매번 5초씩 기다리지 않게 한다.
_GITHUB_VERSION_TTL_OK = 6 * 3600
_GITHUB_VERSION_TTL_FAIL = 30 * 60
_GITHUB_VERSION_CACHE = {'value': None, 'checked_at': 0.0}


def _read_local_version():
    """로컬 VERSION 파일에서 (dashboard, state) 버전을 읽는다."""
    version_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '..', 'VERSION')

    dashboard_ver = '0.2.6'
    state_ver = 'pre-alpha'

    if os.path.exists(version_path):
        try:
            with open(version_path, 'r', encoding='utf-8') as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    line_clean = line.strip().replace('"', '')
                    if line_clean.startswith('dashboard:'):
                        dashboard_ver = line_clean.split(':', 1)[1].strip()
                    elif line_clean.startswith('state:'):
                        state_ver = line_clean.split(':', 1)[1].strip()
        except Exception:
            pass
    return dashboard_ver, state_ver


def _get_github_dashboard_version(force=False):
    """GitHub(stable) VERSION의 dashboard 버전. 실패 시 None (TTL 캐시)."""
    now = time.time()
    cached = _GITHUB_VERSION_CACHE
    ttl = _GITHUB_VERSION_TTL_OK if cached['value'] else _GITHUB_VERSION_TTL_FAIL
    if not force and cached['checked_at'] and now - cached['checked_at'] < ttl:
        return cached['value']

    github_dashboard_ver = None
    try:
        req = Request(_GITHUB_VERSION_URL, headers={'User-Agent': 'BookOasis/1.0'})
        with urlopen(req, timeout=5) as resp:
            text = resp.read().decode('utf-8', errors='replace')
            match = re.search(r'"dashboard"\s*:\s*"([^"]+)"', text)
            if match:
                github_dashboard_ver = match.group(1).strip()
    except Exception:
        github_dashboard_ver = None

    cached['value'] = github_dashboard_ver
    cached['checked_at'] = now
    return github_dashboard_ver


@system_bp.route('/api/media/update-check', methods=['GET'])
@admin_required
def get_update_check():
    """헤더 업데이트 배지용: 현재 버전과 GitHub 최신 버전 비교 (캐시 사용)."""
    current_ver, _ = _read_local_version()
    latest_ver = _get_github_dashboard_version()
    can_update = False
    if latest_ver:
        try:
            can_update, _ = PluginService.can_update_to_github_version(current_ver, latest_ver)
        except Exception:
            can_update = False
    return jsonify({
        'success': True,
        'current': current_ver,
        'latest': latest_ver,
        'can_update': bool(can_update),
    })


@system_bp.route('/api/media/about', methods=['GET'])
def get_about_info():
    if 'user_id' not in session:
        return jsonify({'success': False, 'error': 'Login required'}), 401
    """BookOasis 소프트웨어 정보 및 버전 데이터 리턴"""
    dashboard_ver, state_ver = _read_local_version()

    update_check = {
        'can_update': False,
        'reason': 'github_version_unavailable'
    }

    # 설정 > 정보 화면은 사용자가 직접 연 것이므로 캐시를 건너뛰고 새로 확인한다(배지 캐시도 같이 갱신)
    github_dashboard_ver = _get_github_dashboard_version(force=True)

    if github_dashboard_ver:
        try:
            can_update, reason = PluginService.can_update_to_github_version(dashboard_ver, github_dashboard_ver)
            update_check = {
                'can_update': can_update,
                'reason': reason
            }
        except Exception:
            update_check = {
                'can_update': False,
                'reason': 'version_compare_failed'
            }

    return jsonify({
        'success': True,
        'version': {
            'dashboard': dashboard_ver,
            'state': state_ver
        },
        'github_version': {
            'dashboard': github_dashboard_ver
        },
        'update': update_check,
        'github_url': 'https://github.com/leeyj/BookOasis_stable'
    })

@system_bp.route('/api/client-log', methods=['POST'])
@login_required
def client_log():
    """Viewer diagnostic log (utils/client_diag_log.py). Writes to logs/client_diag.log only while
    an admin has the switch on; otherwise 204 and nothing is written.
    Body: {tag, message} or {lines: [{tag, message}, ...]} (at most 20 lines)."""
    from utils import client_diag_log
    try:
        if not client_diag_log.is_enabled():
            return '', 204
        data = request.get_json(silent=True)
        if not isinstance(data, dict):
            return '', 204
        lines = data.get('lines')
        if isinstance(lines, list):
            items = [x for x in lines[:20] if isinstance(x, dict)]
        else:
            items = [data]
        user_id = session.get('user_id', 'unknown')
        written = 0
        for item in items:
            if client_diag_log.write(user_id, item.get('tag', 'client'), item.get('message', '')):
                written += 1
        return jsonify({'success': True, 'written': written})
    except Exception as e:
        return error_response(e)


@system_bp.route('/api/client-log/state', methods=['GET'])
@login_required
def client_log_state():
    """Whether viewers should send diagnostic snapshots (server clock, so client clock skew does not matter)."""
    from utils import client_diag_log
    st = client_diag_log.state()
    return jsonify({'success': True, 'enabled': st['enabled'], 'remaining_sec': st['remaining_sec']})


@system_bp.route('/api/admin/client-diag', methods=['GET', 'POST'])
@admin_required
def admin_client_diag():
    """Admin switch for the viewer diagnostic log. POST {hours: 1|24|168} turns it on, {off: true} turns it off."""
    from utils import client_diag_log
    try:
        if request.method == 'GET':
            return jsonify({'success': True, **client_diag_log.state(force=True)})
        data = request.get_json(silent=True) or {}
        if data.get('off'):
            st = client_diag_log.disable()
        else:
            try:
                st = client_diag_log.enable(data.get('hours', 24))
            except ValueError as ve:
                return jsonify({'success': False, 'error': str(ve)}), 400
        return jsonify({'success': True, **st})
    except Exception as e:
        return error_response(e)

@system_bp.route('/api/webhook/scan', methods=['GET', 'POST'])
def trigger_scan_via_webhook():
    """외부 CLI 및 마운트 갱신 툴(gd-poller 등) 연동용 토큰 인증 방식 실시간 스캔 트리거 API"""
    token = request.args.get('token') or request.form.get('token')
    library_id = request.args.get('library_id') or request.form.get('library_id')
    db_type = request.args.get('type') or request.form.get('type') or 'general'
    force_param = request.args.get('force') or request.form.get('force')
    force_requeue = True if force_param in ('1', 'true', 'True', 'on') else False
    rel_path = (request.args.get('path') or request.form.get('path') or '').strip()

    # 1. 보안 토큰 검증
    if not verify_webhook_token(token):
        return jsonify({'success': False, 'error': 'Invalid webhook token.'}), 401

    if not library_id:
        return jsonify({'success': False, 'error': 'library_id is required.'}), 400

    try:
        lib_id_int = int(library_id)
    except (ValueError, TypeError):
        return jsonify({'success': False, 'error': 'Invalid library_id format.'}), 400

    # 2. 보관함 존재 여부, 경로 및 카테고리명 조회
    physical_path = None
    lib_name = None
    try:
        from repositories.category_repository import CategoryRepository
        lib_info = CategoryRepository.get_library_by_id(db_type, lib_id_int)
        if lib_info:
            physical_path = lib_info.get('physical_path')
            lib_name = lib_info.get('name')
    except Exception as db_err:
        return jsonify({'success': False, 'error': f'Failed to query library info: {db_err}'}), 500

    if not lib_name or not physical_path:
        return jsonify({'success': False, 'error': f'Library ID {library_id} not found in {db_type}.'}), 404

    # 2-1. path가 지정된 경우: 시리즈/폴더 단위 즉시 동기 스캔 (전체 스캔 큐를 타지 않음)
    if rel_path:
        try:
            from api.routes.scan_routes import _resolve_library_scoped_path, get_db_path_for_scan
            target_path = _resolve_library_scoped_path(physical_path, rel_path)
            if not target_path:
                return jsonify({'success': False, 'error': f'Path not found within library: {rel_path}'}), 404

            db_path = get_db_path_for_scan(db_type)
            from tools.scanner.core import scan_library_path
            # 큐를 거치지 않는 즉시 스캔이라 목록(시리즈 요약 테이블/캐시) 반영을 직접 한다
            from services.scan_refresh_service import track_direct_scan
            with track_direct_scan(db_type, lib_id_int, target_path):
                scan_library_path(db_path, lib_id_int, target_path, force=force_requeue)

            return jsonify({
                'success': True,
                'message': f'"{lib_name} ({db_type})" 내 "{rel_path}" 경로의 스캔 및 등록이 완료되었습니다.'
            })
        except FileNotFoundError as e:
            return jsonify({'success': False, 'error': str(e)}), 404
        except Exception as e:
            return error_response(e)

    # 3. 백그라운드 스캔 대기열 주입 (스캐너 워커 필수 인자 포함)
    try:
        db_path = database.get_db_path(db_type)
        from services.scanner_queue import scanner_queue
        enqueued = scanner_queue.enqueue(
            'library_scan',
            db_type=db_type,
            db_path=db_path,
            library_id=lib_id_int,
            physical_path=physical_path,
            force=force_requeue,
            force_requeue=force_requeue,
            trigger_type='webhook'
        )
        
        if not enqueued:
            return jsonify({
                'success': True,
                'already_queued': True,
                'message': f'"{lib_name} ({db_type})" 스캔 작업이 이미 진행 중이거나 대기열에 존재합니다.'
            }), 200

        return jsonify({
            'success': True,
            'already_queued': False,
            'message': f'"{lib_name} ({db_type})" 스캔 작업이 대기열에 성공적으로 등록되었습니다.'
        })
    except Exception as e:
        return error_response(e)

@system_bp.route('/api/webhook/system/db-engine', methods=['GET'])
@webhook_token_required
def get_db_engine_webhook_api():
    """
    DB 게이트웨이(API)를 거치지 않고 DB에 직접 접속해야 하는 외부 연동 프로그램/플러그인이
    현재 운영 중인 DB 엔진(SQLite/MariaDB)을 사전에 확인할 수 있도록 제공하는 조회 API.
    관리자 세션 없이 기존 스캔 웹훅과 동일한 WEBHOOK_TOKEN으로 인증한다(?token=... 또는 X-Webhook-Token 헤더).
    """
    try:
        is_mariadb = database.is_mariadb_mode()
        return jsonify({
            'success': True,
            'engine': 'mariadb' if is_mariadb else 'sqlite',
            'is_mariadb': is_mariadb
        })
    except Exception as e:
        return error_response(e)
