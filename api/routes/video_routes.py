# -*- coding: utf-8 -*-
"""
video_routes.py – 영상 강좌 목록/커버/스트리밍/재생 진행도 API
"""
import os
import re
import shlex
import subprocess
import threading
from flask import Blueprint, request, Response, jsonify, session
from api.helpers.route_helpers import error_response, current_user_id
from api.auth import login_required, admin_required
import database

from services.playback_progress import overall_progress_pct
from services.reading_progress_service import get_book_complete_percent
video_bp = Blueprint('video_api', __name__)


def _is_safari_or_ios(user_agent):
    """Safari(코덱과 무관하게 mkv 컨테이너 자체를 열 수 없음) 또는 iOS(App Store 정책상
    Chrome/Firefox 등도 전부 WebKit 기반이라 동일 제약)인지 판별한다.
    UA에 'Safari'가 포함된 브라우저가 많으므로(Chrome/Edge 등) 배타 토큰으로 반드시 걸러야 한다."""
    ua = (user_agent or '').lower()
    is_ios = any(token in ua for token in ('iphone', 'ipad', 'ipod'))
    is_desktop_safari = 'safari' in ua and not any(
        token in ua for token in ('chrome', 'chromium', 'crios', 'edg', 'opr', 'firefox', 'fxios')
    )
    return is_ios or is_desktop_safari

VIDEO_MIMETYPE_MAP = {
    'mkv': 'video/x-matroska',
    'mp4': 'video/mp4',
    'm4v': 'video/mp4',
    'mov': 'video/quicktime',
    'webm': 'video/webm',
    'avi': 'video/x-msvideo',
    'ts': 'video/mp2t',
    'wmv': 'video/x-ms-wmv',
    'flv': 'video/x-flv',
}


def _iter_file_chunks(file_path, start=0, length=None, chunk_size=1024 * 256):
    """Yield file content in chunks to avoid loading large video files into memory."""
    remaining = length
    with open(file_path, 'rb') as f:
        if start > 0:
            f.seek(start)

        while True:
            if remaining is None:
                data = f.read(chunk_size)
            else:
                if remaining <= 0:
                    break
                data = f.read(min(chunk_size, remaining))

            if not data:
                break

            yield data
            if remaining is not None:
                remaining -= len(data)


def _send_video_range_response(file_path):
    """
    영상 파일 Range Request (206 Partial Content) 스트리밍 서빙
    """
    if not os.path.exists(file_path):
        return jsonify({'success': False, 'error': 'Video file not found'}), 404

    ext = os.path.splitext(file_path)[1].lstrip('.').lower()
    mimetype = VIDEO_MIMETYPE_MAP.get(ext, 'video/mp4')

    file_size = os.path.getsize(file_path)
    range_header = request.headers.get('Range', None)

    if range_header:
        byte1, byte2 = 0, None
        match = re.search(r'bytes=(\d+)-(\d+)?', range_header)
        if match:
            groups = match.groups()
            if groups[0]:
                byte1 = int(groups[0])
            if groups[1]:
                byte2 = int(groups[1])

        if byte2 is None or byte2 >= file_size:
            byte2 = file_size - 1

        if byte1 >= file_size:
            rv = Response(status=416)
            rv.headers.add('Content-Range', f'bytes */{file_size}')
            rv.headers.add('Accept-Ranges', 'bytes')
            rv.headers.add('Cache-Control', 'no-store, no-transform')
            return rv

        length = byte2 - byte1 + 1

        rv = Response(
            _iter_file_chunks(file_path, start=byte1, length=length),
            206,
            mimetype=mimetype,
            content_type=mimetype,
            direct_passthrough=True
        )
        rv.headers.add('Content-Range', f'bytes {byte1}-{byte2}/{file_size}')
        rv.headers.add('Accept-Ranges', 'bytes')
        rv.headers.add('Content-Length', str(length))
        rv.headers.add('Cache-Control', 'no-store, no-transform')
        return rv

    else:
        rv = Response(
            _iter_file_chunks(file_path),
            200,
            mimetype=mimetype,
            content_type=mimetype,
            direct_passthrough=True
        )
        rv.headers.add('Accept-Ranges', 'bytes')
        rv.headers.add('Content-Length', str(file_size))
        rv.headers.add('Cache-Control', 'no-store, no-transform')
        return rv


def _log_ffmpeg_stderr(proc, video_id, episode_id):
    """트랜스코딩 ffmpeg 프로세스의 stderr를 서버 로그로 흘려보낸다 (파라미터 오류 진단용)."""
    try:
        for line in iter(proc.stderr.readline, b''):
            if not line:
                break
            print(f"[Video-Transcode][vid={video_id} ep={episode_id}] {line.decode('utf-8', errors='replace').rstrip()}")
    except Exception:
        pass


DEFAULT_CPU_TRANSCODE_ARGS = '-c:v libx264 -preset veryfast -crf 23 -c:a aac -b:a 128k'
DEFAULT_VAAPI_TRANSCODE_ARGS = '-vf format=nv12,hwupload -c:v h264_vaapi -qp 24 -c:a aac -b:a 128k'

# 프로세스 생애주기 동안 VAAPI 가용 여부를 device_path 별로 캐싱한다. 요청마다
# ffmpeg -h encoder=... 를 새로 실행하는 건 낭비이고, 하드웨어 상태는 컨테이너 재시작
# 전까지 바뀌지 않으므로 최초 1회(또는 관리자가 "지금 점검"을 눌렀을 때) 갱신하면 충분하다.
_vaapi_availability_cache = {}


def _detect_vaapi_available(device_path):
    if device_path in _vaapi_availability_cache:
        return _vaapi_availability_cache[device_path]

    available = False
    if os.path.exists(device_path):
        rc, out = _run_cmd(['ffmpeg', '-hide_banner', '-h', 'encoder=h264_vaapi'])
        available = bool(rc == 0 and 'Unknown encoder' not in out and 'h264_vaapi' in out)

    _vaapi_availability_cache[device_path] = available
    return available


def _stream_transcoded_video(file_path, video_id=None, episode_id=None):
    """
    브라우저가 원본을 직접 재생할 수 없는 경우(needs_transcode=1)의 폴백 경로.
    정책: 1) 브라우저 직접 재생 우선(이 함수 호출 이전 단계에서 이미 걸러짐)
          2) 안 되면 ffmpeg로 트랜스코딩
          3) ffmpeg는 CPU(libx264) 기본, VAAPI 하드웨어 가속이 감지되면 그것을 사용
    각 모드의 기본 인코딩 옵션은 설정 화면(FFMPEG_TRANSCODE_ARGS/FFMPEG_VAAPI_ARGS)에서
    재정의할 수 있다. 원본 그대로의 Range 서빙과 달리 HTTP Range를 지원하지 않으므로
    (항상 처음부터 파이프 출력), 브라우저에서 임의 위치 탐색(seek) 시 처음부터 다시
    트랜스코딩되어 원본 직접 스트리밍보다 반응이 느릴 수 있다.
    """
    from services.settings_service import SettingsService
    device_path = SettingsService.get('FFMPEG_VAAPI_DEVICE', '/dev/dri/renderD128') or '/dev/dri/renderD128'
    use_vaapi = _detect_vaapi_available(device_path)

    default_args = DEFAULT_VAAPI_TRANSCODE_ARGS if use_vaapi else DEFAULT_CPU_TRANSCODE_ARGS
    setting_key = 'FFMPEG_VAAPI_ARGS' if use_vaapi else 'FFMPEG_TRANSCODE_ARGS'
    args_str = SettingsService.get(setting_key, '') or default_args

    try:
        extra_args = shlex.split(args_str)
    except ValueError as e:
        return jsonify({'success': False, 'error': f'{setting_key} 파싱 실패: {e}'}), 500

    pre_input_args = ['-vaapi_device', device_path] if use_vaapi else []

    cmd = (
        ['ffmpeg', '-nostdin', '-hide_banner', '-loglevel', 'warning']
        + pre_input_args
        + ['-i', file_path]
        + extra_args
        + ['-movflags', 'frag_keyframe+empty_moov+default_base_moof', '-f', 'mp4', 'pipe:1']
    )

    try:
        proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except FileNotFoundError:
        return jsonify({'success': False, 'error': 'ffmpeg 실행 파일을 찾을 수 없습니다.'}), 500

    print(f"[Video-Transcode][vid={video_id} ep={episode_id}] mode={'vaapi' if use_vaapi else 'cpu'} cmd={' '.join(cmd)}")
    threading.Thread(target=_log_ffmpeg_stderr, args=(proc, video_id, episode_id), daemon=True).start()

    import selectors

    # 원본이 rclone 등 원격 마운트(VFS)에 있는 경우, ffmpeg가 파일을 처음 열고
    # 첫 데이터를 내보내기까지(콜드 캐시 -> 원격에서 최초 청크 fetch) 수십 초가 걸릴 수
    # 있다. 반면 스트리밍이 일단 시작된 뒤에 데이터가 끊기는 것은 실제 stall일 가능성이
    # 높으므로, "첫 청크"와 "그 이후"의 허용 무응답 시간을 분리한다.
    FIRST_CHUNK_TIMEOUT_SEC = 60   # 원격 마운트 콜드 캐시 최초 오픈/버퍼링 허용 시간
    STALL_TIMEOUT_SEC = 15         # 스트리밍 시작 후 청크 간 최대 허용 무응답 시간

    def generate():
        sel = selectors.DefaultSelector()
        sel.register(proc.stdout, selectors.EVENT_READ)
        got_first_chunk = False
        try:
            while True:
                timeout = STALL_TIMEOUT_SEC if got_first_chunk else FIRST_CHUNK_TIMEOUT_SEC
                events = sel.select(timeout=timeout)
                if not events:
                    stage = 'STREAM-STALL' if got_first_chunk else 'FIRST-CHUNK-TIMEOUT'
                    print(f"[Video-Transcode][vid={video_id} ep={episode_id}] {stage} detected (no response for {timeout}s) - killing the process")
                    break
                # read1()을 사용해야 한다: 일반 read(n)은 BufferedReader가 n바이트를
                # 채울 때까지 내부적으로 raw read를 반복 호출하므로, select()가 이미
                # "읽을 수 있음"을 알려준 뒤에도 프로세스가 소량만 쓰고 멈추면 여기서
                # 다시 무기한 블로킹된다 (select 기반 타임아웃이 무력화됨, 실측 확인됨).
                # read1()은 내부 raw read를 최대 1회만 호출해 즉시 반환한다.
                chunk = proc.stdout.read1(1024 * 256)
                if not chunk:
                    break
                got_first_chunk = True
                yield chunk
        finally:
            sel.close()
            try:
                proc.stdout.close()
            except Exception:
                pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=5)
                except Exception:
                    try:
                        proc.kill()
                        proc.wait(timeout=3)
                    except Exception:
                        pass
            else:
                try:
                    proc.wait(timeout=1)
                except Exception:
                    pass

    rv = Response(generate(), 200, mimetype='video/mp4', content_type='video/mp4', direct_passthrough=True)
    rv.headers.add('Cache-Control', 'no-store')
    rv.headers.add('X-Video-Transcoded', '1')
    return rv


def _has_video_library_access(vid, row=None):
    user_id = session.get('user_id')
    role = session.get('role')
    if role == 'admin':
        return True
    if not user_id:
        return False

    from repositories.category_repository import CategoryRepository
    if row is None:
        from repositories.video_repository import VideoRepository
        row = VideoRepository.get_video_by_id(vid)
    if not row or not row.get('library_id'):
        return False
    return CategoryRepository.check_user_category_access('video', user_id, row['library_id'])


@video_bp.route('/api/media/videos', methods=['GET'])
@login_required
def list_videos_api():
    """특정 라이브러리에 속한 강좌 카드 목록 조회"""
    library_id = request.args.get('library_id')
    if not library_id:
        return jsonify({'success': False, 'error': 'library_id is required'}), 400

    try:
        library_id_int = int(library_id)
    except (TypeError, ValueError):
        return jsonify({'success': False, 'error': 'Invalid library_id'}), 400

    user_id = session.get('user_id')
    role = session.get('role')
    if role != 'admin':
        from repositories.category_repository import CategoryRepository
        if not CategoryRepository.check_user_category_access('video', user_id, library_id_int):
            return jsonify({'success': False, 'error': '영상 강좌 접근 권한이 없습니다.'}), 403

    from repositories.video_repository import VideoRepository
    rows = VideoRepository.list_videos_by_library(library_id_int)
    return jsonify({'success': True, 'videos': rows})


@video_bp.route('/api/media/videos/<int:vid>', methods=['GET'])
@login_required
def get_video_detail_api(vid):
    """강좌 상세(메타 + 에피소드 목록) 조회"""
    if not _has_video_library_access(vid):
        return jsonify({'success': False, 'error': '영상 강좌 접근 권한이 없습니다.'}), 403

    from repositories.video_repository import VideoRepository
    row = VideoRepository.get_video_by_id(vid)
    if not row:
        return jsonify({'success': False, 'error': 'Video not found'}), 404

    episodes = VideoRepository.get_video_episodes(vid)
    return jsonify({'success': True, 'meta': row, 'episodes': episodes})


@video_bp.route('/api/media/videos/<int:vid>/cover', methods=['GET'])
def get_video_cover(vid):
    """강좌 대표 포스터 이미지 서빙"""
    from repositories.video_repository import VideoRepository
    row = VideoRepository.get_video_by_id(vid)

    if not _has_video_library_access(vid, row=row):
        return jsonify({'success': False, 'error': '영상 강좌 접근 권한이 없습니다.'}), 403

    if row and row.get('poster'):
        from utils.cover_helper import get_or_cache_remote_poster_webp
        cache_path = get_or_cache_remote_poster_webp(row['poster'], 'video', library_id=row.get('library_id'))
        if cache_path:
            from api.stream import send_cached_cover_file
            return send_cached_cover_file(cache_path)

    # Fallback SVG 생성 (캐시 헤더 부여 이유는 오디오북 커버 라우트와 동일)
    title = row.get('title') if row else 'Video'
    from api.stream import _build_fallback_svg, _hash_string
    svg_data = _build_fallback_svg(title, file_format='video', seed=str(vid))
    res = Response(svg_data, mimetype='image/svg+xml')
    res.headers['Cache-Control'] = 'public, max-age=86400'
    res.set_etag(str(_hash_string(f"{title}|video|{vid}")))
    return res


@video_bp.route('/api/media/videos/<int:vid>/episodes/<int:eid>/stream', methods=['GET'])
@login_required
def stream_video_episode(vid, eid):
    """강좌 특정 에피소드 영상 스트리밍"""
    if not _has_video_library_access(vid):
        return jsonify({'success': False, 'error': '영상 강좌 접근 권한이 없습니다.'}), 403

    from repositories.video_repository import VideoRepository
    row = VideoRepository.get_episode_by_id_and_video_id(eid, vid)

    if not row or not row.get('file_path'):
        return jsonify({'success': False, 'error': 'Episode not found'}), 404

    # Lazy 백필이 아직 처리 전(duration<=0)이라 needs_transcode가 미확정인 경우, "일단 원본
    # 그대로 내보내고 본다"고 낙관하면 EAC3/AC3 등 브라우저 비호환 오디오 파일이 무음으로
    # 재생되는 사고가 난다. 그래서 첫 재생 요청 시점에 즉석(JIT)으로 코덱만 빠르게 확인해서
    # needs_transcode를 확정하고 DB에도 반영한다(이후 요청/Lazy 백필은 이 값을 그대로 재사용).
    if not row.get('needs_transcode') and float(row.get('duration') or 0) <= 0:
        from services.video_scanner import _probe_video_info, is_browser_compatible
        duration, width, height, vcodec, acodec, format_name = _probe_video_info(row['file_path'])
        if duration > 0:
            computed_needs_transcode = 0 if is_browser_compatible(row['file_path'], vcodec, acodec, format_name) else 1
            try:
                VideoRepository.update_episode_probe_result(eid, vid, duration, width, height, computed_needs_transcode)
            except Exception as e:
                print(f"[Video-Stream] Failed to save JIT codec analysis result (vid={vid} ep={eid}): {e}")
            row['needs_transcode'] = computed_needs_transcode

    # needs_transcode는 DB에 전역 1개 값으로 저장되어(요청자 브라우저와 무관), mkv 컨테이너가
    # Chrome/Edge 기준으로 "호환"이라 needs_transcode=0으로 확정된 뒤에도 Safari/iOS는 코덱과
    # 무관하게 mkv 컨테이너 자체를 열지 못해 재생이 아예 실패한다(화면 잠금과 무관, 첫 재생부터
    # 실패). 저장된 값과 무관하게 Safari/iOS + mkv 조합에서만 요청 단위로 강제 트랜스코딩한다.
    file_ext = os.path.splitext(row['file_path'])[1].lstrip('.').lower()
    ua = request.headers.get('User-Agent')
    force_transcode_for_safari_mkv = file_ext == 'mkv' and _is_safari_or_ios(ua)
    needs_any_transcode = bool(row.get('needs_transcode')) or force_transcode_for_safari_mkv
    is_safari_ios = _is_safari_or_ios(ua)
    print(f"[Video-Stream] vid={vid} ep={eid} ext={file_ext} needs_transcode={row.get('needs_transcode')} "
          f"force_safari_mkv={force_transcode_for_safari_mkv} is_safari_ios={is_safari_ios} ua={ua}")

    if not needs_any_transcode:
        return _send_video_range_response(row['file_path'])

    # iOS Safari의 기본 <video> 재생 엔진은 우리 기존 트랜스코딩 방식(Content-Length 없는
    # 청크 스트림 + fragmented MP4를 pipe:1로 직결)을 사실상 지원하지 않는다(MediaError
    # code 4, MEDIA_ERR_SRC_NOT_SUPPORTED - 실사용자 리포트로 확인). mkv 컨테이너 문제와
    # 별개로, "트랜스코딩이 필요한 모든 경우"에 Safari/iOS는 HLS(m3u8) 경로로 보낸다 -
    # Safari는 HLS를 <video src="....m3u8">만으로 네이티브 지원한다. Chrome/Edge/Android는
    # 기존 pipe 트랜스코딩 경로를 그대로 사용(이미 커뮤니티에서 정상 동작 확인됨).
    if is_safari_ios:
        return _stream_hls_for_safari(row['file_path'], vid, eid)

    return _stream_transcoded_video(row['file_path'], vid, eid)


def _stream_hls_for_safari(file_path, vid, eid):
    """Safari/iOS 전용: 온디맨드 HLS(m3u8) 생성을 보장하고 플레이리스트를 반환한다."""
    from services import video_hls_service as hls
    from services.settings_service import SettingsService

    device_path = SettingsService.get('FFMPEG_VAAPI_DEVICE', '/dev/dri/renderD128') or '/dev/dri/renderD128'
    use_vaapi = _detect_vaapi_available(device_path)
    default_args = DEFAULT_VAAPI_TRANSCODE_ARGS if use_vaapi else DEFAULT_CPU_TRANSCODE_ARGS
    setting_key = 'FFMPEG_VAAPI_ARGS' if use_vaapi else 'FFMPEG_TRANSCODE_ARGS'
    args_str = SettingsService.get(setting_key, '') or default_args

    try:
        extra_args = shlex.split(args_str)
    except ValueError as e:
        return jsonify({'success': False, 'error': f'{setting_key} 파싱 실패: {e}'}), 500

    hls.ensure_hls_generation(eid, file_path, use_vaapi, device_path, extra_args)
    manifest = hls.wait_for_playlist(eid)
    if manifest is None:
        return jsonify({'success': False, 'error': 'HLS 스트림 준비 중입니다. 잠시 후 다시 시도해주세요.'}), 503

    segment_base_url = f"/api/media/videos/{vid}/episodes/{eid}/hls-segment/"
    rewritten = hls.rewrite_playlist_segment_urls(manifest, segment_base_url)

    rv = Response(rewritten, 200, mimetype='application/vnd.apple.mpegurl', content_type='application/vnd.apple.mpegurl')
    rv.headers.add('Cache-Control', 'no-store')
    return rv


@video_bp.route('/api/media/videos/<int:vid>/episodes/<int:eid>/hls-segment/<segment_name>', methods=['GET'])
@login_required
def stream_video_hls_segment(vid, eid, segment_name):
    """Safari/iOS HLS 재생용 개별 .ts 세그먼트 서빙."""
    if not _has_video_library_access(vid):
        return jsonify({'success': False, 'error': '영상 강좌 접근 권한이 없습니다.'}), 403

    from services import video_hls_service as hls
    path = hls.get_segment_path(eid, segment_name)
    if not path:
        return jsonify({'success': False, 'error': 'Segment not found'}), 404

    from flask import send_file
    rv = send_file(path, mimetype='video/mp2t', conditional=True)
    rv.headers['Cache-Control'] = 'no-store'
    return rv


@video_bp.route('/api/media/videos/<int:vid>/episodes/<int:eid>/subtitle', methods=['GET'])
@login_required
def get_video_episode_subtitle(vid, eid):
    """에피소드 자막 사이드카(SMI/SRT/VTT)를 WebVTT로 변환해 서빙한다."""
    if not _has_video_library_access(vid):
        return jsonify({'success': False, 'error': '영상 강좌 접근 권한이 없습니다.'}), 403

    from repositories.video_repository import VideoRepository
    row = VideoRepository.get_episode_by_id_and_video_id(eid, vid)
    if not row or not row.get('subtitle_path'):
        return jsonify({'success': False, 'error': 'Subtitle not found'}), 404

    from services.subtitle_converter import convert_subtitle_to_vtt
    vtt_text = convert_subtitle_to_vtt(row['subtitle_path'])
    if vtt_text is None:
        return jsonify({'success': False, 'error': 'Subtitle conversion failed'}), 500

    return Response(vtt_text, mimetype='text/vtt', content_type='text/vtt; charset=utf-8')


@video_bp.route('/api/media/videos/<int:vid>/progress', methods=['GET', 'POST'])
@login_required
def video_progress_api(vid):
    if not _has_video_library_access(vid):
        return jsonify({'success': False, 'error': '영상 강좌 접근 권한이 없습니다.'}), 403

    user_id = current_user_id()
    from repositories.video_repository import VideoRepository

    if request.method == 'POST':
        data = request.get_json(force=True, silent=True) or {}
        episode_id = data.get('current_episode_id')
        current_time = float(data.get('current_time', 0.0))
        playback_rate = float(data.get('playback_rate', 1.0))
        is_completed = 1 if data.get('is_completed') else 0
        episode_row = None

        if episode_id is not None:
            try:
                episode_id_int = int(episode_id)
            except (TypeError, ValueError):
                return jsonify({'success': False, 'error': 'Invalid current_episode_id'}), 400

            episode_row = VideoRepository.get_episode_by_id_and_video_id(episode_id_int, vid)
            if not episode_row:
                return jsonify({'success': False, 'error': 'Episode does not belong to video'}), 400
            episode_id = episode_id_int

        total_pct = 100.0 if is_completed else 0.0
        if not is_completed:
            try:
                episodes = VideoRepository.get_video_episodes(vid)
                total_pct = overall_progress_pct(episodes, episode_id, current_time) or 0.0
            except Exception:
                pass

        try:
            VideoRepository.save_video_progress(vid, user_id, episode_id, current_time, total_pct, playback_rate, is_completed)

            episode_progress_pct = 0.0
            episode_is_completed = 0
            if episode_id is not None and episode_row:
                episode_duration = float(episode_row.get('duration') or 0.0)
                if episode_duration > 0:
                    episode_progress_pct = min(100.0, max(0.0, (current_time / episode_duration) * 100.0))
                    episode_is_completed = 1 if episode_progress_pct >= get_book_complete_percent(user_id) else 0
                if is_completed:
                    episode_progress_pct = 100.0
                    episode_is_completed = 1
                VideoRepository.save_video_episode_progress(
                    vid, user_id, episode_id, current_time, episode_progress_pct, episode_is_completed
                )

            # 홈의 최근 본 목록 캐시(최대 1시간)를 비워 진행률이 바로 보이게 한다 (오디오북과 같은 처리)
            try:
                from utils.redis_helper import redis_delete_pattern
                redis_delete_pattern(f"cache:history*:video:{user_id}:*")
            except Exception:
                pass

            return jsonify({
                'success': True,
                'episode_id': episode_id,
                'episode_progress_pct': episode_progress_pct,
                'episode_is_completed': episode_is_completed,
            })
        except Exception as e:
            return error_response(e)
    else:
        progress_row = VideoRepository.get_video_progress(vid, user_id)
        return jsonify({'success': True, 'progress': progress_row})


def _count_active_ffmpeg_processes():
    """/proc를 스캔해 현재 컨테이너 안에서 실행 중인 ffmpeg 프로세스 수를 센다(procps 같은
    별도 패키지 설치 없이 확인 가능). VAAPI 점검이 간헐적으로 8초 타임아웃 나는 현상이
    커뮤니티에서 보고됐는데, 점검 자체가 쓰는 명령(-hwaccels 등)은 GPU/디바이스를 전혀
    건드리지 않는 가벼운 조회라 디바이스 경합으로는 설명이 안 되고, 실제로는 다른 영상이
    이미 CPU 트랜스코딩 중이어서 저사양 환경의 CPU 스케줄링 경합으로 이 점검용 ffmpeg조차
    8초 안에 못 끝나는 것으로 추정된다. 원인 파악을 위해 점검 결과에 이 수치를 노출한다."""
    count = 0
    try:
        for pid in os.listdir('/proc'):
            if not pid.isdigit():
                continue
            try:
                with open(f'/proc/{pid}/comm', 'r') as f:
                    if f.read().strip() == 'ffmpeg':
                        count += 1
            except (OSError, PermissionError):
                continue
    except OSError:
        return None
    return count


def _run_cmd(cmd, timeout=8):
    """서브프로세스를 실행하고 (returncode, 출력) 튜플을 반환. 실행 파일이 없으면 (None, 에러메시지)."""
    try:
        completed = subprocess.run(
            cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
            text=True, timeout=timeout, check=False
        )
        return completed.returncode, completed.stdout or ''
    except FileNotFoundError:
        return None, '실행 파일을 찾을 수 없습니다 (PATH 미등록 또는 미설치).'
    except Exception as e:
        return None, str(e)


@video_bp.route('/api/media/videos/check-vaapi', methods=['GET'])
@admin_required
def check_vaapi_support():
    """현재 컨테이너/서버 환경에서 ffmpeg VAAPI 하드웨어 가속 트랜스코딩이 실제로
    가능한지 단계별로 점검한다 (ffmpeg 빌드 지원 여부 -> 인코더 존재 여부 ->
    /dev/dri 디바이스 패스스루 여부 -> vainfo로 드라이버 실동작 확인)."""
    device_path = request.args.get('device', '/dev/dri/renderD128')
    # device는 os.path.exists()와 vainfo --device 인자로 그대로 흘러간다 - 셸을 거치지
    # 않아(subprocess 리스트 인자) 명령 인젝션은 불가능하지만, 검증 없이는 임의 경로의
    # 존재 여부를 캐내는 경로 프로빙 오라클로 악용될 수 있다. VAAPI 디바이스 노드
    # 형태(/dev/dri/renderD128, /dev/dri/card0 등)만 허용한다.
    if not re.match(r'^/dev/dri/[A-Za-z0-9_.-]+$', device_path):
        return jsonify({'success': False, 'error': 'device 경로는 /dev/dri/ 아래의 디바이스 노드 이름만 허용됩니다 (예: /dev/dri/renderD128).'}), 400

    result = {
        'ffmpeg_found': False,
        'hwaccels_supported': False,
        'encoder_available': False,
        'buildconf_enabled': False,
        'device_path': device_path,
        'device_exists': os.path.exists(device_path),
        'vainfo_found': False,
        'vainfo_output': None,
        'active_ffmpeg_count': None,
        'overall': 'unavailable',
        'detail': [],
    }

    active_ffmpeg_count = _count_active_ffmpeg_processes()
    result['active_ffmpeg_count'] = active_ffmpeg_count
    if active_ffmpeg_count is not None:
        note = ' (CPU 경합으로 이 점검 자체가 타임아웃될 수 있음)' if active_ffmpeg_count > 0 else ''
        result['detail'].append(f'[동시 실행 중인 ffmpeg] {active_ffmpeg_count}개{note}')

    rc, out = _run_cmd(['ffmpeg', '-hide_banner', '-hwaccels'])
    if rc is None:
        result['detail'].append(f'ffmpeg 실행 실패: {out}')
    else:
        result['ffmpeg_found'] = True
        result['hwaccels_supported'] = 'vaapi' in out.lower()
        result['detail'].append(f"[-hwaccels] {'vaapi 감지됨' if result['hwaccels_supported'] else 'vaapi 미감지'}")

    if result['ffmpeg_found']:
        rc2, out2 = _run_cmd(['ffmpeg', '-hide_banner', '-h', 'encoder=h264_vaapi'])
        result['encoder_available'] = bool(rc2 == 0 and 'Unknown encoder' not in out2 and 'h264_vaapi' in out2)
        result['detail'].append(f"[encoder=h264_vaapi] {'사용 가능' if result['encoder_available'] else '사용 불가'}")

        rc3, out3 = _run_cmd(['ffmpeg', '-hide_banner', '-buildconf'])
        result['buildconf_enabled'] = '--enable-vaapi' in out3
        result['detail'].append(
            f"[buildconf] {'--enable-vaapi 포함' if result['buildconf_enabled'] else '--enable-vaapi 미확인(런타임 동적 로딩 방식일 수 있어 참고용)'}"
        )

    result['detail'].append(
        f"[디바이스] {device_path} {'존재함' if result['device_exists'] else '존재하지 않음 (docker-compose에 /dev/dri 패스스루 필요)'}"
    )

    rc4, out4 = _run_cmd(['vainfo', '--display', 'drm', '--device', device_path])
    if rc4 is None:
        result['detail'].append(f"[vainfo] 실행 불가: {out4} (libva-utils 미설치일 수 있음, 필수는 아님)")
    else:
        result['vainfo_found'] = True
        result['vainfo_output'] = out4.strip()[:2000]
        result['detail'].append(f"[vainfo] 종료코드={rc4}{' (정상)' if rc4 == 0 else ''}")

    if not result['ffmpeg_found']:
        result['overall'] = 'error'
    elif result['device_exists'] and result['encoder_available'] and result['hwaccels_supported']:
        result['overall'] = 'ok' if rc4 == 0 else 'partial'
    else:
        result['overall'] = 'unavailable'

    # 실제 스트리밍 경로(_detect_vaapi_available)가 참조하는 캐시를 이 수동 점검 결과로 갱신한다.
    # 그래야 관리자가 드라이버를 설치/디바이스를 새로 붙인 뒤 "지금 점검"만 눌러도(컨테이너
    # 재시작 없이) 다음 트랜스코딩 요청부터 바로 VAAPI를 타게 된다.
    _vaapi_availability_cache[device_path] = result['overall'] in ('ok', 'partial')

    return jsonify({'success': True, **result})
