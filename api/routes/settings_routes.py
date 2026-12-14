# -*- coding: utf-8 -*-
"""
settings_routes.py – 시스템 설정 관리 라우터
"""
import os
from flask import Blueprint, request, jsonify, session
from api.helpers.route_helpers import error_response
from services.settings_service import SettingsService
from services.scheduler_service import SchedulerService
from api.auth import admin_required, login_required
from utils.i18n import _t

settings_bp = Blueprint('settings', __name__)

MAX_SETTINGS_REQUEST_BYTES = 32 * 1024
MAX_SETTING_KEY_LENGTH = 64
MAX_SETTING_VALUE_DEFAULT_LENGTH = 4096
SETTING_VALUE_LIMITS = {
    'RCLONE_RC_URL': 512,
    'LAZY_SCAN_CRON': 100,
    'SCAN_IGNORE_PATTERNS': 4096,
    'TIMEZONE': 64,
    'SEARCH_SHORTCUT': 64,
    'PROXY_HEADER_TRUSTED_IPS': 2048,
    'WEBHOOK_TOKEN': 512,
    'WEBHOOK_EVENT_SECRET': 1024,
    'HOME_WIDGET_LAYOUT': 8192,
    'ADULT_GENRE_TAG_KEYWORDS': 2048,
}

# applySettingsToUI()가 모든 로그인 사용자의 화면 렌더링/동작에 사용하는 값들.
# 민감한 키(RCLONE_RC_URL, WEBHOOK_TOKEN, DB 풀 크기 등)는 절대 포함하지 않는다 -
# 그런 값은 /api/media/settings(관리자 전용)로만 제공된다.
PUBLIC_UI_SETTING_KEYS = (
    'EPAPER_WEB_DEVICE',  # 사용자 값만, 표에 있는 id일 때만 내려간다(컨텍스트 메뉴 "기기용 받기" 표시 조건)
    'BOOK_THUMBNAIL_WIDTH',
    'PAGE_LIMIT',
    'HIDE_COMPLETED_IN_HISTORY',
    'TAG_FILTER_SEARCH_SCOPE_ALL',
    'SHOW_TXT_NO_COVER_INFO_BANNER',
    'SHOW_SIDEBAR_CATEGORY_ALL',
    'HDD_AGGRESSIVE_WARMUP',
    'AUDIO_MINI_PLAYER_MODE',
    'AUDIO_RIGHT_DOCK_DIM_ENABLED',
    'TTS_ENABLED',
    'TTS_WAKE_LOCK',
    'TTS_PREGEN_ENABLED',
    'DETAIL_VOLUME_GRID_VIEW',
    'COLLAPSE_DETAIL_GENRE_TAGS',
    'SHOW_CONTENT_RATING_BADGE',
    'SMART_RECOMMEND_ENABLED',
    'BOOK_RECOMMEND_ENABLED',
    'HOME_DASHBOARD_PLUGIN_MODE',
    'DETAIL_VIEW_PROVIDER_GENERAL',
    'DETAIL_VIEW_PROVIDER_ADULT',
    'DETAIL_VIEW_PROVIDER_AUDIOBOOK',
    'DETAIL_VIEW_PROVIDER_VIDEO',
)

# 사용자가 자신의 계정에서 개인화(override)할 수 있는 설정 키.
# 관리자 전역 설정(DB_POOL_SIZE, LAZY_SCAN_CRON, TIMEZONE, RCLONE_RC_URL, WEBHOOK_TOKEN 등
# 보안/스캔/시스템 값)은 절대 포함하지 않는다 - 이 목록은 UI/열람 취향에 한정된다.
USER_OVERRIDABLE_SETTING_KEYS = (
    'DASHBOARD_THEME',
    'SHOW_DASHBOARD_INSIGHTS',
    'VIEWER_FONT_SIZE',
    'VIEWER_FONT_FAMILY',
    'DETAIL_VOLUME_GRID_VIEW',
    'COLLAPSE_DETAIL_GENRE_TAGS',
    'SHOW_CONTENT_RATING_BADGE',
    'AUDIO_MINI_PLAYER_MODE',
    'AUDIO_RIGHT_DOCK_DIM_ENABLED',
    'SHOW_SIDEBAR_CATEGORY_ALL',
    'HIDE_COMPLETED_IN_HISTORY',
    'TAG_FILTER_SEARCH_SCOPE_ALL',
    'SHOW_TXT_NO_COVER_INFO_BANNER',
    'SMART_RECOMMEND_ENABLED',
    'BOOK_RECOMMEND_ENABLED',
    'HOME_DASHBOARD_PLUGIN_MODE',
    'HOME_WIDGET_LAYOUT',
    'BOOK_COMPLETE_PERCENT',
    'EPAPER_WEB_DEVICE',
    'EPAPER_FEED_DEVICE',
)

# 사용자 값만 쓰는 키: 전역값으로 넘어가지 않는다(관리자 스위치 없음). 조회 API에도 전역값을 섞지 않는다.
USER_ONLY_SETTING_KEYS = ('EPAPER_WEB_DEVICE', 'EPAPER_FEED_DEVICE')

@settings_bp.route('/api/media/settings', methods=['GET'])
@admin_required
def get_system_settings():
    """모든 시스템 설정값 조회"""
    # 예전에는 도서관 종류(adult/audiobook/video)별로 settings 테이블을 따로 두고
    # ?type= 쿼리로 구분했으나, 실제로는 모두 general과 동일하거나(adult) 아무도
    # 편집한 적 없는 시드 기본값(audiobook/video)뿐이었다. 지금은 general 하나만
    # 읽고 쓰므로 type 파라미터는 무시한다 - 캐시된 구버전 JS가 여전히 붙여 보내도
    # 에러 없이 동작하도록 값만 받고 사용하지 않는다.
    try:
        settings = SettingsService.get_all()
        return jsonify({'success': True, 'settings': settings})
    except Exception as e:
        return error_response(e)

@settings_bp.route('/api/media/settings/public', methods=['GET'])
@login_required
def get_public_ui_settings():
    """
    화면 렌더링/동작에 필요한 공개 설정값만 반환 (관리자 여부와 무관하게 모든 로그인
    사용자가 조회 가능). 관리자가 저장한 값이 일반 사용자 세션에도 동일하게 반영되도록
    최초 로드 시 이 엔드포인트를 사용한다.
    """
    try:
        all_settings = SettingsService.get_all()
        user_id = session.get('user_id')
        public_settings = {}
        # 전역 settings 테이블에 행이 아예 없는 키(관리자 화면에 대응 필드가 없는
        # 사용자 전용 설정, 예: DETAIL_VOLUME_GRID_VIEW)는 all_settings에 없어서
        # 예전 방식(all_settings.items()를 순회하며 필터링)으로는 사용자가 저장한
        # override 값이 있어도 응답에서 통째로 누락됐다. PUBLIC_UI_SETTING_KEYS를
        # 기준으로 순회해야 그런 키의 override도 정상적으로 내려간다.
        for k in PUBLIC_UI_SETTING_KEYS:
            if k in USER_ONLY_SETTING_KEYS:
                from services import epaper_service
                kind = 'web' if k == 'EPAPER_WEB_DEVICE' else 'feed'
                device = epaper_service.user_device(user_id, kind)
                public_settings[k] = device['model_id'] if device['model'] else ''
            elif k in USER_OVERRIDABLE_SETTING_KEYS:
                effective = SettingsService.get_effective(k, user_id=user_id, default=all_settings.get(k))
                if effective is not None:
                    public_settings[k] = effective
            elif k in all_settings:
                public_settings[k] = all_settings[k]
        if 'TTS_PREGEN_ENABLED' in public_settings:
            # 듣기 엔진이 Phonon이면 서버 미리 만들기가 꺼진다(tts_pregen_service.is_enabled) — 메뉴·목록도 숨긴다
            from services.tts_pregen_service import is_enabled as tts_pregen_enabled
            if not tts_pregen_enabled():
                public_settings['TTS_PREGEN_ENABLED'] = '0'
        return jsonify({'success': True, 'settings': public_settings})
    except Exception as e:
        return error_response(e)

@settings_bp.route('/api/media/settings', methods=['POST'])
@admin_required
def update_system_setting():
    """시스템 설정값 추가 및 업데이트"""
    content_length = request.content_length
    if content_length is not None and content_length > MAX_SETTINGS_REQUEST_BYTES:
        return jsonify({'success': False, 'error': '설정 요청 본문이 너무 큽니다.'}), 413

    key = request.form.get('key', '').strip()
    value = request.form.get('value', '').strip()
    
    if not key:
        return jsonify({'success': False, 'error': _t('api.err_setting_key_required')}), 400
    if len(key) > MAX_SETTING_KEY_LENGTH:
        return jsonify({'success': False, 'error': f'설정 키 길이는 최대 {MAX_SETTING_KEY_LENGTH}자까지 허용됩니다.'}), 400

    if key == 'CLIENT_DIAG_UNTIL':
        # Only /api/admin/client-diag and the MCP tool set it (they limit the duration to 1h/24h/7d).
        return jsonify({'success': False, 'error': 'CLIENT_DIAG_UNTIL is set from the viewer diagnostic log switch.'}), 400

    max_value_len = SETTING_VALUE_LIMITS.get(key, MAX_SETTING_VALUE_DEFAULT_LENGTH)
    if len(value) > max_value_len:
        return jsonify({'success': False, 'error': f'설정 값 길이는 최대 {max_value_len}자까지 허용됩니다. ({key})'}), 400

    if key == 'DB_POOL_SIZE':
        try:
            val = int(value)
            if val < 1 or val > 50:
                raise ValueError()
        except ValueError:
            return jsonify({'success': False, 'error': _t('api.err_db_pool_size_range')}), 400

    if key == 'TTS_ENGINE' and value not in ('phonon', 'supertonic'):
        return jsonify({'success': False, 'error': 'TTS_ENGINE must be phonon or supertonic'}), 400

    if key == 'TTS_AUDIO_ROOT' and value and not os.path.isabs(value):
        return jsonify({'success': False, 'error': '음성 저장 경로는 비워두거나 절대경로여야 합니다.'}), 400

    if key == 'COVER_STORAGE_ROOT' and value and not os.path.isabs(value):
        return jsonify({'success': False, 'error': '커버 저장 경로는 비워두거나 절대경로여야 합니다.'}), 400

    try:
        SettingsService.set(key, value)
        if key == 'DB_POOL_SIZE':
            import database
            database.invalidate_pool_size_cache()
        if key in ('LAZY_SCAN_CRON', 'TIMEZONE'):
            try:
                SchedulerService.reload_all_jobs()
                print(f"[API] Scheduler reloaded due to {key} change: {value}")
            except Exception as e_sched:
                print(f"[API WARNING] Failed to reload scheduler on {key} change: {e_sched}")
        if key == 'COVER_STORAGE_ROOT':
            from services.cover_storage_service import invalidate_cache
            invalidate_cache()
        if key in ('TTS_PREGEN_ENABLED', 'TTS_AUDIO_ROOT', 'TTS_ENGINE'):
            from services.tts_pregen_service import invalidate_root_cache, wake_worker
            invalidate_root_cache()
            wake_worker()
        return jsonify({'success': True, 'message': _t('api.msg_setting_saved', key=key)})
    except Exception as e:
        return error_response(e)

def _epaper_device_info(user_id):
    """설정 화면용: 고를 수 있는 기기 목록(쓰는 곳별)과 사용자의 두 설정 상태(찾을 수 없는 id 포함)."""
    from services import epaper_service
    from services.epaper import PROFILES, devices

    def _model(m):
        return {'id': m.id, 'name': m.name, 'name_en': m.name_en, 'profile': m.profile,
                'verified': bool(m.verified and PROFILES[m.profile].device_verified)}

    info = {'models': {kind: [_model(m) for m in devices.models_for(kind)] for kind in ('web', 'feed')}}
    for kind in ('web', 'feed'):
        d = epaper_service.user_device(user_id, kind)
        info[kind] = {'model_id': d['model_id'], 'missing': d['missing']}
    return info


@settings_bp.route('/api/media/settings/user', methods=['GET'])
@login_required
def get_user_settings():
    """호출한 사용자 본인의 설정 오버라이드 + 전역 기본값을 병합한 유효값 반환."""
    user_id = session.get('user_id')
    try:
        effective = {}
        globals_ = SettingsService.get_all()
        user_overrides = SettingsService.get_all_user_settings(user_id)
        for k in USER_OVERRIDABLE_SETTING_KEYS:
            if k in user_overrides:
                effective[k] = user_overrides[k]
            elif k in globals_ and k not in USER_ONLY_SETTING_KEYS:
                effective[k] = globals_[k]
        return jsonify({'success': True, 'settings': effective, 'overrides': user_overrides,
                        'epaper': _epaper_device_info(user_id)})
    except Exception as e:
        return error_response(e)

@settings_bp.route('/api/media/settings/user', methods=['POST'])
@login_required
def update_user_setting():
    """호출한 사용자 본인의 설정 오버라이드 저장 (허용 목록 내 키만)."""
    user_id = session.get('user_id')
    key = request.form.get('key', '').strip()
    value = request.form.get('value', '').strip()
    if key not in USER_OVERRIDABLE_SETTING_KEYS:
        return jsonify({'success': False, 'error': f'허용되지 않은 사용자 설정 키입니다: {key}'}), 400
    max_value_len = SETTING_VALUE_LIMITS.get(key, MAX_SETTING_VALUE_DEFAULT_LENGTH)
    if len(value) > max_value_len:
        return jsonify({'success': False, 'error': f'설정 값 길이는 최대 {max_value_len}자까지 허용됩니다. ({key})'}), 400
    if key == 'BOOK_COMPLETE_PERCENT':
        from services.reading_progress_service import parse_book_complete_percent, invalidate_book_complete_percent
        if parse_book_complete_percent(value) is None:
            return jsonify({'success': False, 'error': _t('api.err_book_complete_percent_range')}), 400
    if key in USER_ONLY_SETTING_KEYS:
        # 기기 모델 id: 빈 값(없음) 또는 표에 있고 쓰는 곳이 맞는 id만. 저장 실패는 화면에 알린다.
        from services.epaper import devices
        kind = 'web' if key == 'EPAPER_WEB_DEVICE' else 'feed'
        if value and not devices.usable_for(devices.get_model(value), kind):
            return jsonify({'success': False, 'error': 'epaper_device_not_allowed'}), 400
        try:
            from repositories.settings_repository import SettingsRepository
            SettingsRepository.set_user_value(user_id, key, value)
        except Exception as e:
            print(f"[EPAPER] device setting save failed user={user_id} key={key}: {e}")
            return jsonify({'success': False, 'error': 'save_failed'}), 500
        return jsonify({'success': True, 'message': _t('api.msg_setting_saved', key=key),
                        'epaper': _epaper_device_info(user_id)})
    try:
        SettingsService.set_user_value(user_id, key, value)
        if key == 'BOOK_COMPLETE_PERCENT':
            invalidate_book_complete_percent(user_id)
        return jsonify({'success': True, 'message': _t('api.msg_setting_saved', key=key)})
    except Exception as e:
        return error_response(e)

@settings_bp.route('/api/media/settings/trigger-lazy-scan', methods=['POST'])
@admin_required
def trigger_lazy_scan_api():
    """Lazy 표지 스캔 강제 즉시 실행 API"""
    try:
        from services.scheduler_service import run_lazy_scanner_job
        import threading
        threading.Thread(
            target=run_lazy_scanner_job,
            daemon=True
        ).start()
        return jsonify({'success': True, 'message': _t('api.msg_lazy_scanner_triggered')})
    except Exception as e:
        return error_response(e)

@settings_bp.route('/api/media/settings/custom-themes', methods=['GET'])
@login_required
def get_custom_themes():
    """themes/*.yaml 검증 통과분의 id/label 목록 (테마 선택 드롭다운 동적 렌더링용)."""
    try:
        from services.custom_theme_service import get_themes
        themes = [{'id': t['id'], 'label': t['label']} for t in get_themes()]
        return jsonify({'success': True, 'themes': themes})
    except Exception as e:
        return error_response(e)

@settings_bp.route('/api/media/settings/custom-themes.css', methods=['GET'])
@login_required
def get_custom_themes_css():
    """검증 통과한 커스텀 테마들을 [data-app-theme="id"] CSS 블록으로 렌더링."""
    try:
        from flask import Response
        from services.custom_theme_service import generate_css
        response = Response(generate_css(), mimetype='text/css')
        response.headers['Cache-Control'] = 'no-cache, must-revalidate'
        return response
    except Exception as e:
        return error_response(e)

@settings_bp.route('/api/media/settings/custom-themes/rescan', methods=['POST'])
@admin_required
def rescan_custom_themes():
    """themes/ 디렉토리를 다시 스캔해 캐시를 갱신 (관리자 전용)."""
    try:
        from services.custom_theme_service import load_themes, get_last_rejected
        loaded_count, rejected_count = load_themes()
        return jsonify({
            'success': True,
            'loaded_count': loaded_count,
            'rejected': get_last_rejected(),
        })
    except Exception as e:
        return error_response(e)

@settings_bp.route('/api/media/settings/cover-storage/migrate', methods=['POST'])
@admin_required
def migrate_cover_storage():
    """기본 커버 경로(./covers)에 남은 파일을 현재 설정된 커버 저장 루트로 백그라운드 이관 (관리자 전용)."""
    try:
        from services.cover_storage_service import start_migration
        started, error = start_migration()
        if not started:
            return jsonify({'success': False, 'error': error}), 400
        return jsonify({'success': True, 'message': '커버 파일 이관을 시작했습니다.'})
    except Exception as e:
        return error_response(e)

@settings_bp.route('/api/media/settings/cover-storage/migrate/status', methods=['GET'])
@admin_required
def get_cover_storage_migrate_status():
    """진행 중인/마지막 커버 이관 상태 조회 (관리자 전용)."""
    try:
        from services.cover_storage_service import get_migration_status
        return jsonify({'success': True, 'status': get_migration_status()})
    except Exception as e:
        return error_response(e)

@settings_bp.route('/api/admin/mcp-pending-changes', methods=['GET'])
@admin_required
def get_mcp_pending_changes():
    """MCP Tier B(대량/파괴적 작업) 제안 목록 조회 (관리자 전용). status 쿼리파라미터로
    필터 가능(pending/approved/rejected), 생략 시 전체."""
    try:
        from services.mcp_proposal_service import McpProposalService
        status = request.args.get('status') or None
        return jsonify({'success': True, 'changes': McpProposalService.list_pending(status=status)})
    except Exception as e:
        return error_response(e)

@settings_bp.route('/api/admin/mcp-pending-changes/<int:change_id>/approve', methods=['POST'])
@admin_required
def approve_mcp_pending_change(change_id):
    """MCP Tier B 제안을 승인해 실제로 DB에 반영한다 (관리자 전용). MCP_WRITE_ENABLED
    설정과 무관하게 항상 동작한다 - 이건 관리자가 인증된 웹 세션에서 직접 누르는 액션."""
    try:
        from services.mcp_proposal_service import McpProposalService
        result = McpProposalService.approve(change_id, session.get('user_id'))
        return jsonify(result)
    except ValueError as ve:
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as e:
        return error_response(e)

@settings_bp.route('/api/admin/mcp-pending-changes/<int:change_id>/reject', methods=['POST'])
@admin_required
def reject_mcp_pending_change(change_id):
    """MCP Tier B 제안을 거부한다 (관리자 전용) - DB에는 아무 것도 쓰지 않는다."""
    try:
        from services.mcp_proposal_service import McpProposalService
        data = request.get_json(silent=True) or {}
        result = McpProposalService.reject(change_id, session.get('user_id'), note=data.get('note'))
        return jsonify(result)
    except ValueError as ve:
        return jsonify({'success': False, 'error': str(ve)}), 400
    except Exception as e:
        return error_response(e)
