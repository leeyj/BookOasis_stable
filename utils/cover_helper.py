# -*- coding: utf-8 -*-
import os
import time
import hashlib
import contextlib
import contextvars
import functools
import threading


# Poster cache folder name per db_type. Only these keep per-library poster caches (covers/<name>/<library_id>).
POSTER_CACHE_CATEGORY_BY_DB_TYPE = {'audiobook': 'audio', 'video': 'video'}


def poster_cache_library_dir(db_type, library_id):
    """Per-library poster cache folder, or None when this db_type has none.
    Removed together with the category on delete."""
    category = POSTER_CACHE_CATEGORY_BY_DB_TYPE.get(db_type)
    if not category or library_id is None:
        return None
    from services.cover_storage_service import get_covers_dir
    return os.path.join(get_covers_dir(), category, str(int(library_id)))


def _poster_cache_paths(poster_source, category, library_id):
    from services.cover_storage_service import get_covers_dir
    covers_dir = get_covers_dir()
    cache_dir = os.path.join(covers_dir, category, str(library_id)) if library_id is not None else os.path.join(covers_dir, category)
    source_hash = hashlib.md5(str(poster_source).encode('utf-8')).hexdigest()
    base = os.path.join(cache_dir, source_hash)
    return cache_dir, f"{base}.webp", f"{base}.none", f"{base}.sig"


def _source_signature(path):
    """로컬 포스터 파일의 수정시각:크기. 원격 마운트에서도 목록 정보라 다운로드가 없다. 못 읽으면 None."""
    try:
        st = os.stat(path)
        return f"{int(st.st_mtime)}:{st.st_size}"
    except OSError:
        return None


def _read_text(path):
    try:
        with open(path, 'r', encoding='utf-8') as f:
            return f.read().strip()
    except OSError:
        return None


def _write_text(path, text):
    try:
        with open(path, 'w', encoding='utf-8') as f:
            f.write(text or '')
    except OSError:
        pass


def poster_cache_outdated(poster_source, category, library_id=None):
    """캐시된 WebP가 있는데 원본(같은 경로)이 그 뒤 바뀌었으면 True. 스캐너가 updated_at을 올려
    화면 표지 주소(?t=)를 바꾸는 데 쓴다. URL 포스터·캐시 없음·서명 없음·원본 못 읽음은 False."""
    if not poster_source or str(poster_source).startswith(('http://', 'https://')):
        return False
    _dir, cache_path, _marker, sig_path = _poster_cache_paths(poster_source, category, library_id)
    if not os.path.exists(cache_path):
        return False
    saved, current = _read_text(sig_path), _source_signature(poster_source)
    return bool(saved and current and saved != current)


def drop_outdated_poster_cache(poster_source, category, library_id=None):
    """스캐너용: 원본(같은 경로)이 캐시를 만든 뒤 바뀌었으면 낡은 캐시(.webp/.sig)나 '표지 없음' 표시(.none)를 지운다.
    화면 요청은 원본을 다시 보지 않으므로(verify_source=False) 다음 요청이 새로 만들게 하려면 여기서 지워야 한다.
    URL 포스터는 받기 실패 기록(.fail)을 지워 이어지는 스캔 받기가 한 번 다시 받게 한다(강제 재스캔 = 다시 시도).
    지웠으면 True(호출부가 updated_at을 올려 표지 주소 ?t=를 바꾼다 - 브라우저에 남은 기본 그림도 바뀜). 원본 못 읽음은 False."""
    if not poster_source:
        return False
    _dir, cache_path, none_marker, sig_path = _poster_cache_paths(poster_source, category, library_id)
    if str(poster_source).startswith(('http://', 'https://')):
        fail_marker = _fail_marker_path(cache_path)
        if not os.path.exists(fail_marker):
            return False
        try:
            os.remove(fail_marker)
        except OSError:
            return False
        return True
    current = _source_signature(poster_source)
    if not current:
        return False
    stale = []
    if os.path.exists(cache_path):
        saved = _read_text(sig_path)
        if saved and saved != current:
            stale = [cache_path, sig_path]
    elif os.path.exists(none_marker):
        marked = _read_text(none_marker)
        if marked and marked != current:
            stale = [none_marker]
    for path in stale:
        try:
            os.remove(path)
        except OSError:
            pass
    return bool(stale)


def get_or_cache_remote_poster_webp(poster_source, category, library_id=None, verify_source=False):
    """오디오북/영상 강좌 포스터(로컬 경로 또는 원격 URL)를 covers/{category}/{library_id}/ 아래
    WebP로 변환해 로컬 캐시하고, 캐시 파일의 절대 경로를 반환한다. 도서 표지가
    covers/{library_id}/... 로 라이브러리별로 나뉘는 것과 동일한 구조를 맞춘다
    (라이브러리 삭제 시 정리하기 쉽고, 한 폴더에 파일이 무한정 쌓이는 것도 방지).

    보통은 스캔 때 미리 만들어지고(cache_poster_at_scan), 여기서는 아직 없는 로컬 표지만 처음 요청 때 만든다.
    URL 포스터는 여기서 받지 않는다 - 캐시가 없으면 None(스캔이 받는다). 캐시 키(파일명)는
    포스터 소스 문자열(경로/URL)의 MD5 해시라서 소스가 바뀌면 새 해시로 재캐싱된다.
    같은 경로의 파일을 덮어쓴 경우(cover.jpg 교체)는 옆의 .sig(원본 수정시각:크기)가 달라져
    다시 만든다. 원본을 못 읽으면(마운트 끊김) 있는 캐시를 그대로 쓴다. .sig가 없던 예전 캐시는
    다시 만들지 않고 현재 서명만 기록한다(업그레이드 직후 원격 원본을 한꺼번에 다시 읽지 않게).
    실패 시 None을 반환하며, 호출부는 기존 폴백(SVG 플레이스홀더)을 그대로 사용하면 된다.

    verify_source=False (화면 요청): 캐시(.webp)나 표지 없음 표시(.none)가 있으면 원본을 stat하지 않고 바로 답한다.
    원본이 rclone 마운트에 있으면 stat 한 번이 드라이브 목록 호출이 되어, 스크롤 때 표지 한 장이 1~2초씩
    스레드를 잡고 있었다(2026-11-30 홈 서버 실측). 원본 교체는 스캐너가 verify_source=True로 확인해 다시 만든다.
    """
    if not poster_source:
        return None

    cache_dir, cache_path, none_marker, sig_path = _poster_cache_paths(poster_source, category, library_id)
    is_remote = str(poster_source).startswith(('http://', 'https://'))

    if is_remote:
        # URL 포스터는 스캔 때만 받는다(cache_poster_at_scan). 화면 요청은 절대 받지 않는다(2026-11-30 결정):
        # 응답 없는 주소 하나가 요청마다 약 10초 스레드를 잡아, 100개면 스레드 12개가 모두 묶여 서버 전체가 멈췄다.
        if os.path.exists(cache_path) and os.path.getsize(cache_path) > 0:
            return cache_path
        return None

    if not verify_source:
        if os.path.exists(cache_path) and os.path.getsize(cache_path) > 0:
            return cache_path
        if os.path.exists(none_marker):
            return None

    os.makedirs(cache_dir, exist_ok=True)
    signature = _source_signature(poster_source)

    if os.path.exists(cache_path) and os.path.getsize(cache_path) > 0:
        if signature is None:
            return cache_path
        saved = _read_text(sig_path)
        if not saved:
            _write_text(sig_path, signature)
            return cache_path
        if saved == signature:
            return cache_path
        # 같은 경로의 원본이 바뀌었다 → 아래에서 다시 만든다

    if signature is None:
        return None
    from services.audiobook_scanner import AUDIO_EXTENSIONS, read_embedded_cover, read_metadata_json_cover
    lower = str(poster_source).lower()
    if lower.endswith('.json') or lower.endswith(AUDIO_EXTENSIONS):
        # metadata.json 내장 표지 / 음악 곡 파일의 내장 아트. 없으면 .none(원본 서명)을 남겨 그리드를 열 때마다
        # 원격 파일을 다시 여는 일을 막는다. 원본이 바뀌면(서명이 다르면) 한 번 다시 본다.
        if os.path.exists(none_marker):
            marked = _read_text(none_marker)
            if not marked:
                _write_text(none_marker, signature)  # 예전 빈 표시: 다시 읽지 않고 서명만 기록
                return None
            if marked == signature:
                return None
        img_data = read_metadata_json_cover(poster_source) if lower.endswith('.json') else read_embedded_cover(poster_source)
        if not img_data:
            _write_text(none_marker, signature)
            return None
    else:
        try:
            with open(poster_source, 'rb') as f:
                img_data = f.read()
        except Exception:
            return None

    if not img_data:
        return None

    return _write_poster_cache(poster_source, img_data, cache_path, sig_path, none_marker, signature)


def _write_poster_cache(poster_source, img_data, cache_path, sig_path, none_marker, signature):
    """이미지 바이트를 표지 캐시(WebP)로 저장하고 원본 서명(.sig)을 남긴다. 실패 시 None."""
    from tools.scanner.cover import save_as_thumbnail_webp
    try:
        import io
        from PIL import Image
        from utils.safe_image import open_image
        with open_image(io.BytesIO(img_data)) as img:
            save_as_thumbnail_webp(img, cache_path)
        if signature:
            _write_text(sig_path, signature)
        for marker in (none_marker, _fail_marker_path(cache_path)):
            if os.path.exists(marker):
                try:
                    os.remove(marker)
                except OSError:
                    pass
        return cache_path
    except Exception as e:
        print(f"[Cover-Cache] Poster WebP conversion failed ({poster_source}): {e}")
        return None


def cache_poster_at_scan(poster_source, category, library_id=None, preloaded_bytes=None):
    """스캔 때 표지 캐시를 미리 만든다(일반 도서처럼 스캔이 끝나면 표지가 준비된 상태, 2.9.6).
    결과: 'made'(새로 만듦) / 'kept'(캐시가 원본과 같아 아무것도 읽지 않음) / 'none'(원본에 표지 없음) /
          'skipped'(포스터 없음) / 'failed'.

    preloaded_bytes: 스캐너가 이미 읽은 metadata.json의 내장 표지 바이트. 넘기면 원본을 다시 읽지 않는다.
    없으면 기존 지연 생성 함수(get_or_cache_remote_poster_webp)로 폴더 이미지·로컬 곡 내장 아트를 읽어 만든다.
    원격 곡 파일은 호출부(스캐너)가 넘기지 않는다(태그만 읽어도 곡 전체를 받게 됨).
    URL 포스터는 여기서만 받는다(화면 요청은 받지 않음). 캐시가 있으면 'kept', 받기 실패 기록(.fail)이 있으면
    다시 받지 않고 'failed' - .fail은 강제 재스캔(drop_outdated_poster_cache)이 지운다. 호스트에 닿지 못하면
    'deferred'(.fail 없음 - 다음 스캔이 다시 시도)."""
    if not poster_source:
        return 'skipped'
    try:
        if str(poster_source).startswith(('http://', 'https://')):
            return _cache_url_poster_at_scan(poster_source, category, library_id)
        cache_dir, cache_path, none_marker, sig_path = _poster_cache_paths(poster_source, category, library_id)
        signature = _source_signature(poster_source)
        if signature is None:
            return 'failed'
        if os.path.exists(cache_path) and os.path.getsize(cache_path) > 0:
            saved = _read_text(sig_path)
            if not saved:
                _write_text(sig_path, signature)  # 예전 캐시: 다시 만들지 않고 서명만 기록(지연 생성과 같은 규칙)
                return 'kept'
            if saved == signature:
                return 'kept'
        os.makedirs(cache_dir, exist_ok=True)
        if preloaded_bytes:
            made = _write_poster_cache(poster_source, preloaded_bytes, cache_path, sig_path, none_marker, signature)
            return 'made' if made else 'failed'
        if get_or_cache_remote_poster_webp(poster_source, category, library_id=library_id, verify_source=True):
            return 'made'
        return 'none' if os.path.exists(none_marker) else 'failed'
    except Exception as e:
        print(f"[Cover-Cache] scan-time poster cache failed ({poster_source}): {e}")
        return 'failed'

def rebuild_poster_cache(poster_source, category, library_id=None, preloaded_bytes=None, skip_audio_reads=False):
    """Cover-only scan: rebuild the poster cache even when it looks current (same rule as the book
    cover scan, which re-extracts every cover). Clears the .fail/.none markers on success.
    Result: 'made' / 'none' (source has no image) / 'skipped' (no source, or a remote track file
    with skip_audio_reads) / 'failed' (source unreadable or download failed) / 'kept' (URL poster
    whose cache exists - same URL, same image, not downloaded again) / 'deferred' (URL host
    unreachable in this scan; no .fail, the next scan tries again).
    The existing cache is only replaced after new bytes are in hand, so an unreachable mount
    keeps the cover that is already shown."""
    if not poster_source:
        return 'skipped'
    source = str(poster_source)
    try:
        cache_dir, cache_path, none_marker, sig_path = _poster_cache_paths(source, category, library_id)
        if source.startswith(('http://', 'https://')):
            # 같은 주소면 같은 그림이다(캐시 키 = 주소 해시): 있는 캐시는 다시 받지 않는다. 그래서 표지 새로고침은
            # URL 표지에서 '빠진 것만 받기'가 되고, 예전 .fail(시도도 안 하고 남은 것 포함)도 여기서 한 번 다시 받는다.
            if os.path.exists(cache_path) and os.path.getsize(cache_path) > 0:
                return 'kept'
            failed_hosts = _scan_failed_hosts.get()
            if _host_deferred(failed_hosts, _url_host(source)):
                return 'deferred'
            img_data, host_down = _scan_fetch(source, failed_hosts)
            if not img_data:
                if host_down:
                    return 'deferred'
                _mark_fetch_failure(cache_path)
                return 'failed'
            os.makedirs(cache_dir, exist_ok=True)
            return 'made' if _write_poster_cache(source, img_data, cache_path, sig_path, none_marker, None) else 'failed'

        from services.audiobook_scanner import AUDIO_EXTENSIONS, read_embedded_cover, read_metadata_json_cover
        lower = source.lower()
        is_audio = lower.endswith(AUDIO_EXTENSIONS)
        if is_audio and skip_audio_reads:
            return 'skipped'
        signature = _source_signature(source)
        if signature is None:
            return 'failed'
        os.makedirs(cache_dir, exist_ok=True)
        if preloaded_bytes:
            img_data = preloaded_bytes
        elif lower.endswith('.json'):
            img_data = read_metadata_json_cover(source)
        elif is_audio:
            img_data = read_embedded_cover(source)
        else:
            try:
                with open(source, 'rb') as f:
                    img_data = f.read()
            except OSError:
                return 'failed'
        if not img_data:
            if lower.endswith('.json') or is_audio:
                # The embedded image is gone: drop the old cover and remember "none" for this signature
                for path in (cache_path, sig_path):
                    if os.path.exists(path):
                        try:
                            os.remove(path)
                        except OSError:
                            pass
                _write_text(none_marker, signature)
                return 'none'
            return 'failed'
        return 'made' if _write_poster_cache(source, img_data, cache_path, sig_path, none_marker, signature) else 'failed'
    except Exception as e:
        print(f"[Cover-Cache] poster cache rebuild failed ({poster_source}): {e}")
        return 'failed'


REMOTE_POSTER_MAX_BYTES = 10 * 1024 * 1024


# URL 포스터 받기 실패 기록(.fail). 시간으로 풀리지 않는다(사용자 결정 2026-11-30): 죽은 주소는 저절로 살아나지
# 않는다. 그래서 .fail은 호스트가 응답했는데 받지 못한 주소(404 등 HTTP 오류, 이미지가 아님)에만 남긴다 -
# 연결 실패·시간 초과·호스트 쉬는 중은 'deferred'(2026-12-14). 받기는 스캔만 하며(화면 요청은 받지 않음),
# .fail이 있으면 일반 스캔은 다시 받지 않는다. 지우는 곳은 강제 재스캔(drop_outdated_poster_cache)과 표지
# 새로고침(rebuild_poster_cache)이며, 주소가 바뀌면 캐시 키(해시)가 달라 자동으로 다시 시도한다.
def _fail_marker_path(cache_path):
    return cache_path[:-len('.webp')] + '.fail'


# .fail 내용 형식. 3.2.9부터 'v2 <epoch>'. 그 전 형식(숫자만)에는 호스트를 건너뛰며 시도도 안 하고 쓴 것이 섞여 있어
# (커뮤니티 보고: 한 서버에 9만여 개) 죽은 주소라는 근거가 없다 - 실패로 보지 않고 다음 스캔이 한 번 다시 받는다.
# 다시 실패하면 v2로 덮여 그 뒤로는 다시 받지 않는다. 일반 스캔이 어차피 도는 폴더에서 받으므로 별도 작업이 필요 없다.
_FAIL_MARKER_VERSION = 'v2'


def _mark_fetch_failure(cache_path):
    """URL 포스터 받기 실패를 .fail에 남긴다('v2 <epoch 초>', 시각은 진단용)."""
    try:
        os.makedirs(os.path.dirname(cache_path), exist_ok=True)
    except OSError:
        return
    _write_text(_fail_marker_path(cache_path), f'{_FAIL_MARKER_VERSION} {int(time.time())}')


def _has_fetch_failure(cache_path):
    """받기 실패 기록이 있으면 True. 3.2.9 이전 형식(숫자만)은 False - 한 번 다시 받게 한다."""
    marker = _fail_marker_path(cache_path)
    if not os.path.exists(marker):
        return False
    return (_read_text(marker) or '').startswith(_FAIL_MARKER_VERSION + ' ')


# 스캔 때 URL 포스터 받기: 연결 3초 / 읽기 10초(2026-11-30 결정). 응답 없는 주소는 IPv4·IPv6를 차례로 시도해
# 예전 5초 하나로는 주소당 약 10초가 걸렸다. 연결되면 큰 이미지도 받을 수 있게 읽기는 넉넉히 둔다.
SCAN_POSTER_FETCH_TIMEOUT = (3, 10)

# 한 카테고리 스캔 동안 연결 실패·시간 초과가 난 호스트 -> 다시 시도해 볼 시각(monotonic). 그때까지 같은 호스트의
# 나머지 주소는 기다리지 않고 'deferred'(CDN이 통째로 막혔거나 인터넷이 끊긴 서버에서 주소마다 시간 초과를 겪지 않게).
# 'deferred'는 .fail을 남기지 않는다: 시도하지 않은 주소는 죽은 주소가 아니다(2026-12-14, 커뮤니티 보고 - 한 번의
# 시간 초과로 같은 CDN 주소 9만여 개가 영구 .fail이 됐다). 쉬는 시간이 지나면 다음 주소 하나가 시험 요청이 되고,
# 호스트가 응답하면(404 포함) 막힘이 풀린다. 404 같은 HTTP 오류는 그 주소만 .fail.
_scan_failed_hosts = contextvars.ContextVar('scan_failed_poster_hosts', default=None)
HOST_RETRY_AFTER_SEC = 60

# 같은 호스트에 스캔이 보내는 요청 사이 최소 간격(초당 2건). 수십만 개를 쉬지 않고 받다가 CDN이 끊는 것을 막는다.
HOST_MIN_INTERVAL_SEC = 0.5
_host_next_slot = {}
_host_slot_lock = threading.Lock()


def _wait_host_slot(host):
    if not host:
        return
    with _host_slot_lock:
        now = time.monotonic()
        slot = max(now, _host_next_slot.get(host, 0.0))
        _host_next_slot[host] = slot + HOST_MIN_INTERVAL_SEC
    if slot > now:
        time.sleep(slot - now)


def _host_deferred(failed_hosts, host):
    """이 스캔에서 아직 쉬는 중인 호스트면 True(받지 않음)."""
    if failed_hosts is None or not host or host not in failed_hosts:
        return False
    return time.monotonic() < failed_hosts[host]


def _scan_fetch(url, failed_hosts):
    """스캔용 URL 받기: 호스트 간격을 지키고, 결과로 호스트 막힘을 갱신한다. (bytes or None, host_down)"""
    host = _url_host(url)
    _wait_host_slot(host)
    img_data, host_down = _fetch_public_image_ex(url, REMOTE_POSTER_MAX_BYTES, SCAN_POSTER_FETCH_TIMEOUT, 'Remote poster')
    if failed_hosts is not None and host:
        if host_down:
            failed_hosts[host] = time.monotonic() + HOST_RETRY_AFTER_SEC
        else:
            failed_hosts.pop(host, None)
    return img_data, host_down


@contextlib.contextmanager
def poster_fetch_scope():
    """카테고리 스캔 한 번 = 호스트 건너뛰기 범위 하나. 이미 범위 안이면 바깥 범위를 그대로 쓴다."""
    if _scan_failed_hosts.get() is not None:
        yield
        return
    token = _scan_failed_hosts.set({})
    try:
        yield
    finally:
        _scan_failed_hosts.reset(token)


def with_poster_fetch_scope(func):
    @functools.wraps(func)
    def wrapper(*args, **kwargs):
        with poster_fetch_scope():
            return func(*args, **kwargs)
    return wrapper


def _url_host(url):
    from urllib.parse import urlsplit
    try:
        return (urlsplit(url).hostname or '').lower()
    except ValueError:
        return ''


def _cache_url_poster_at_scan(url, category, library_id):
    cache_dir, cache_path, none_marker, sig_path = _poster_cache_paths(url, category, library_id)
    if os.path.exists(cache_path) and os.path.getsize(cache_path) > 0:
        return 'kept'
    if _has_fetch_failure(cache_path):
        return 'failed'
    failed_hosts = _scan_failed_hosts.get()
    if _host_deferred(failed_hosts, _url_host(url)):
        print(f"[Cover-Cache] Remote poster deferred - host unreachable earlier in this scan ({url})")
        return 'deferred'
    img_data, host_down = _scan_fetch(url, failed_hosts)
    if not img_data:
        if host_down:
            return 'deferred'  # 연결 실패·시간 초과는 일시 장애 - 다음 스캔이 다시 시도한다
        _mark_fetch_failure(cache_path)
        return 'failed'
    os.makedirs(cache_dir, exist_ok=True)
    if _write_poster_cache(url, img_data, cache_path, sig_path, none_marker, None):
        return 'made'
    _mark_fetch_failure(cache_path)  # 받았지만 이미지가 아님(깨진 파일·HTML 오류 페이지)
    return 'failed'


def fill_missing_poster_cache(poster_source, category, library_id=None):
    """일반 스캔이 건너뛰는(등록·변경 없음) 항목용: 표지 캐시가 아직 없을 때만 만든다.
    URL 포스터와 이미지 파일만 본다(metadata.json·곡 내장 아트는 처리 때 이미 만들었거나 일부러 미룬 것).
    캐시·.fail·.none이 있으면 로컬 파일 확인만 하고 끝난다. 결과는 cache_poster_at_scan과 같고, 볼 것이 없으면 'skipped'."""
    if not poster_source:
        return 'skipped'
    source = str(poster_source)
    _dir, cache_path, none_marker, _sig = _poster_cache_paths(source, category, library_id)
    if os.path.exists(cache_path) and os.path.getsize(cache_path) > 0:
        return 'kept'
    is_url = source.startswith(('http://', 'https://'))
    if not is_url:
        from utils.media_types import IMAGE_EXTENSIONS
        if not source.lower().endswith(IMAGE_EXTENSIONS):
            return 'skipped'
    if _has_fetch_failure(cache_path) or os.path.exists(none_marker):
        return 'skipped'
    return cache_poster_at_scan(source, category, library_id)


def _fetch_public_image(url, max_bytes, timeout, label):
    """Download an image URL through services/ssrf_guard (private/loopback IPs blocked, every redirect
    re-checked) with a size cap. Returns bytes, or None on block/failure/non-2xx (reason logged)."""
    return _fetch_public_image_ex(url, max_bytes, timeout, label)[0]


def _fetch_public_image_ex(url, max_bytes, timeout, label):
    """_fetch_public_image + whether the host itself looked down (connection error or timeout),
    so a scan can skip that host's remaining URLs. Returns (bytes or None, host_down)."""
    import requests
    from services.ssrf_guard import (
        SSRFBlockedError,
        fetch_public_url_with_redirect_revalidation,
        read_capped,
    )
    host_errors = (requests.exceptions.ConnectionError, requests.exceptions.Timeout)
    try:
        response = fetch_public_url_with_redirect_revalidation(url, method='GET', timeout=timeout)
    except SSRFBlockedError as e:
        print(f"[Cover-Cache] {label} blocked ({url}): {e.reason}")
        return None, False
    except Exception as e:
        print(f"[Cover-Cache] {label} fetch failed ({url}): {e}")
        return None, isinstance(e, host_errors)
    try:
        if not response.ok:
            print(f"[Cover-Cache] {label} fetch failed ({url}): HTTP {response.status_code}")
            return None, False
        return (read_capped(response, max_bytes) or None), False
    except SSRFBlockedError as e:
        print(f"[Cover-Cache] {label} too large ({url}): {e.reason}")
        return None, False
    except Exception as e:
        print(f"[Cover-Cache] {label} fetch failed ({url}): {e}")
        return None, isinstance(e, host_errors)
    finally:
        response.close()


def get_or_cache_external_image_webp(url, category, max_bytes=2 * 1024 * 1024, timeout=5):
    """플러그인이 클라이언트 요청마다 넘기는 임의의 외부 이미지 URL(방송사 로고 등)을
    안전하게 받아와 WebP로 로컬 캐싱한다. get_or_cache_remote_poster_webp()와 같이
    - services/ssrf_guard.py로 사설/루프백 IP 여부를 검증하고(_fetch_public_image),
    - 응답 크기를 max_bytes로 캡해 과도한 다운로드를 막는다.
    다만 이 리소스들은 도메인이 소스마다 제각각이라(방송사/채널별 CDN) 사용자 화이트리스트
    등록까지 요구하면 실사용이 불가능해, 도메인 제한 없이 사설 IP만 차단한다(SSRF 최소 방어).
    실패 시 None을 반환한다."""
    if not url or not str(url).startswith(('http://', 'https://')):
        return None

    from tools.scanner.cover import save_as_thumbnail_webp
    from services.cover_storage_service import get_covers_dir
    cache_dir = os.path.join(get_covers_dir(), category)
    os.makedirs(cache_dir, exist_ok=True)

    source_hash = hashlib.md5(str(url).encode('utf-8')).hexdigest()
    cache_path = os.path.join(cache_dir, f"{source_hash}.webp")

    if os.path.exists(cache_path) and os.path.getsize(cache_path) > 0:
        return cache_path

    img_data = _fetch_public_image(url, max_bytes, timeout, 'External image')
    if not img_data:
        return None

    try:
        import io
        from PIL import Image
        from utils.safe_image import open_image
        with open_image(io.BytesIO(img_data)) as img:
            save_as_thumbnail_webp(img, cache_path)
        return cache_path
    except Exception as e:
        print(f"[Cover-Cache] External image WebP conversion failed ({url}): {e}")
        return None


def get_cover_image_with_t(cover_image, updated_at):
    """표지 이미지명에 캐시 갱신용 타임스탬프를 덧붙여 반환"""
    if not cover_image:
        return ''
    if not updated_at:
        return cover_image
    import datetime
    try:
        if isinstance(updated_at, str):
            dt = datetime.datetime.fromisoformat(updated_at.replace(' ', 'T'))
            ts = int(dt.timestamp())
        elif hasattr(updated_at, 'timestamp'):
            ts = int(updated_at.timestamp())
        else:
            ts = int(datetime.datetime.now().timestamp())
    except Exception:
        ts = 0
    return f"{cover_image}?t={ts}"

_SERIES_COVER_MEM_CACHE = {}

def resolve_series_cover(series_name, lib_id, db_cover, covers_dir, conn=None, candidates_rows=None, allow_series_cover=True, db_type='general'):
    """시리즈 대표 커버의 물리적 실존을 카테고리별 분할 구조에 맞추어 검사하고,
    유실된 경우 실존하는 다른 도서 커버로 대체(Fallback) - 순수 파이썬 In-Memory Dict 초고속 연동
    """
    series_hash = hashlib.md5(str(series_name or '').encode('utf-8')).hexdigest()
    cache_key = f"{db_type}:{lib_id}:{series_hash}"

    # 1. Fast path: db_cover가 이미 API URL이거나 유효한 파일명 형태면 디스크 IO 없이 즉시 반환 (수만 건 전체보기 시 0.001초 응답)
    if db_cover:
        db_cover_str = str(db_cover).strip()
        if db_cover_str.startswith('/') or db_cover_str.startswith('http') or ('.' in os.path.basename(db_cover_str) and not db_cover_str.endswith('/') and not db_cover_str.endswith('\\')):
            _SERIES_COVER_MEM_CACHE[cache_key] = db_cover_str
            return db_cover_str

    # 2. 순수 파이썬 In-Memory Dict 룩업
    cached_cover = _SERIES_COVER_MEM_CACHE.get(cache_key)
    if cached_cover:
        return str(cached_cover)

    # 카테고리 분할 경로
    series_cover_name = f"{lib_id}/series_{series_hash}.jpg" if lib_id is not None else f"series_{series_hash}.jpg"
    series_cover_path = os.path.join(covers_dir, str(series_cover_name))
    
    # 구형 레거시 경로
    legacy_series_cover_name = f"series_{series_hash}.jpg"
    legacy_series_cover_path = os.path.join(covers_dir, str(legacy_series_cover_name))

    resolved_cover = None

    if allow_series_cover:
        if os.path.exists(series_cover_path) and os.path.getsize(series_cover_path) > 0:
            resolved_cover = series_cover_name
        elif os.path.exists(legacy_series_cover_path) and os.path.getsize(legacy_series_cover_path) > 0:
            resolved_cover = legacy_series_cover_name

    if not resolved_cover and db_cover:
        resolved_cover = str(db_cover)

    # Fallback 탐색
    if not resolved_cover:
        if candidates_rows is not None:
            for cand in candidates_rows:
                cand_cover = cand.get('cover_image')
                if cand_cover:
                    cand_cover_str = str(cand_cover)
                    cand_path = os.path.join(covers_dir, cand_cover_str)
                    if os.path.exists(cand_path) and os.path.getsize(cand_path) > 0:
                        resolved_cover = cand_cover_str
                        break
        else:
            from repositories.book_repository import BookRepository
            try:
                candidates = BookRepository.get_series_cover_candidates(db_type, series_name, lib_id)
                for cand in candidates:
                    cand_cover = cand.get('cover_image')
                    if cand_cover:
                        cand_cover_str = str(cand_cover)
                        cand_path = os.path.join(covers_dir, cand_cover_str)
                        if os.path.exists(cand_path) and os.path.getsize(cand_path) > 0:
                            resolved_cover = cand_cover_str
                            break
            except Exception as e:
                print(f"[resolve_series_cover WARNING] Failed to fetch cover candidates: {e}")

    final_cover = resolved_cover or (str(db_cover) if db_cover else '')
    if final_cover:
        cleaned_final = final_cover.strip().rstrip('/\\')
        if not cleaned_final or '.' not in os.path.basename(cleaned_final):
            final_cover = ''

    # 2. 파이썬 메모리 Dict에 저장
    if final_cover:
        _SERIES_COVER_MEM_CACHE[cache_key] = final_cover

    return final_cover


def invalidate_series_cover_cache(db_type='general', lib_id=None, series_name=None):
    """표지 변경/스캔 완료 시 해당 시리즈의 In-Memory 커버 캐시 파기"""
    global _SERIES_COVER_MEM_CACHE
    if series_name is not None and lib_id is not None:
        series_hash = hashlib.md5(series_name.encode('utf-8')).hexdigest()
        cache_key = f"{db_type}:{lib_id}:{series_hash}"
        _SERIES_COVER_MEM_CACHE.pop(cache_key, None)
    else:
        _SERIES_COVER_MEM_CACHE.clear()



