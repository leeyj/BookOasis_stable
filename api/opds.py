# -*- coding: utf-8 -*-
"""
opds.py – OPDS (외부 뷰어 앱 연동) 라우터
  - /opds               : 일반 OPDS 최상위 피드 (Basic Auth 필수)
  - /opds-adult         : 성인 전용 OPDS 피드 (Basic Auth 필수, admin 권한 검사)
  - /opds/library/<id>  : 라이브러리 하위 시리즈 목록
  - /opds/series/…      : 시리즈 단행본 다운로드 링크
  - /opds/download/…    : 개별 도서 파일 전송
"""
import hmac
import mimetypes
import os
import secrets
import threading
import time
import hashlib

from flask import Blueprint, Response, jsonify, request, send_file, session  # type: ignore[reportMissingImports]
import database
from api.cache import LRUCache
from api.opds_common.auth import authenticate_basic_auth_user, unauthorized_response
from api.opds_common.xml import atom_response, build_external_request_url, get_external_base_url, get_page_params
from api.opds_common.xml_opds import build_opds_standard_xml, wants_pse_stream
from services.opds_service import (
    get_book_entries,
    get_favorite_entries,
    get_library_list,
    get_recently_added_entries,
    get_recently_read_entries,
    get_series_entries,
    search_books_entries,
)
from api.opds_common.permissions import feed_viewer
from utils.i18n import _t

opds_bp = Blueprint('media_opds', __name__)


# ─── 인증 헬퍼 ───────────────────────────────────────────────

_auth_cache: dict = {}
_auth_lock = threading.Lock()
_AUTH_CACHE_TTL = 300

def _session_user(is_adult: bool = False):
    if not session.get('user_id'):
        return None
    role = session.get('role')
    if is_adult and role != 'admin':
        return None
    return {
        'id': session.get('user_id'),
        'username': session.get('username'),
        'role': role,
    }


def _get_authenticated_user(is_adult: bool = False):
    """OPDS용 DB 기반 Basic Auth 인증 검사 및 사용자 정보 반환 (세션 폴백 지원)"""
    auth = request.authorization
    if not auth or not auth.username or not auth.password:
        return _session_user(is_adult=is_adult)

    key = hashlib.sha256(f"{auth.username}:{auth.password}".encode()).hexdigest()
    now = time.time()

    cached = _auth_cache.get(key)
    if cached is not None:
        expires, user = cached
        if now < expires:
            if is_adult and user.get('role') != 'admin':
                return None
            return user

    with _auth_lock:
        cached = _auth_cache.get(key)
        if cached is not None:
            expires, user = cached
            if now < expires:
                if is_adult and user.get('role') != 'admin':
                    return None
                return user
            _auth_cache.pop(key, None)

        user = authenticate_basic_auth_user(auth.username, auth.password, require_admin=False)
        if not user:
            return None

        user_meta = {
            'id': user['id'],
            'username': user['username'],
            'role': user['role'],
        }
        _auth_cache[key] = (time.time() + _AUTH_CACHE_TTL, user_meta)

        if is_adult and user_meta['role'] != 'admin':
            _auth_cache.pop(key, None)
            return None
        return user_meta


def _check_auth(is_adult: bool = False) -> bool:
    return _get_authenticated_user(is_adult=is_adult) is not None


def _feed_viewer(is_adult: bool = False):
    """(viewer, cache tag) for list feeds, or (None, None) when not authenticated."""
    from api.opds_common.permissions import feed_viewer, viewer_cache_tag
    user = _get_authenticated_user(is_adult=is_adult)
    if not user:
        return None, None
    viewer = feed_viewer(user)
    return viewer, viewer_cache_tag(viewer)


def _not_found():
    return Response('not found', status=404, mimetype='text/plain')


def _unauthorized():
    return unauthorized_response('BookOasis OPDS Catalog')


# ─── Signed URL (다운로드 토큰) ────────────────────────────────
# Moon+ Reader가 다운로드 확인 후 재요청 시 인증 없이 요청하는 문제 해결
# HMAC 서명 토큰을 URL에 포함하여 Basic Auth 없이도 파일 접근 허용

# 서명 키: SIGN_SECRET → 앱 SECRET_KEY → 프로세스별 임의 값. 예전에는 공개 저장소에 적힌 고정 기본값을 써서
# SIGN_SECRET을 따로 두지 않은 서버(문서화된 적 없음 = 사실상 전부)에서 누구나 다운로드 토큰을 만들 수 있었다.
_SIGN_SECRET = os.getenv('SIGN_SECRET') or os.getenv('SECRET_KEY') or secrets.token_hex(32)
_SIGN_TTL = 3600  # 1시간


def _make_download_token(db_type: str, book_id: int, user_id: int) -> str:
    """HMAC-SHA256 서명 토큰 생성 (db_type:book_id:user_id:expires)"""
    expires = int(time.time()) + _SIGN_TTL
    msg = f"{db_type}:{book_id}:{user_id}:{expires}"
    sig = hmac.new(_SIGN_SECRET.encode(), msg.encode(), hashlib.sha256).hexdigest()
    return f"{sig}:{expires}:{user_id}"


def _verify_download_token(db_type: str, book_id: int, token: str) -> bool:
    """다운로드 토큰 검증 (만료 및 HMAC 검증)"""
    try:
        sig, expires_str, uid_str = token.split(':')
        expires = int(expires_str)
        user_id = int(uid_str)
    except Exception:
        return False
    if time.time() > expires:
        return False
    msg = f"{db_type}:{book_id}:{user_id}:{expires}"
    expected = hmac.new(_SIGN_SECRET.encode(), msg.encode(), hashlib.sha256).hexdigest()
    return hmac.compare_digest(sig, expected)


# ─── Atom XML 생성 ────────────────────────────────────────────

OPDS_CACHE_TTL = 60  # seconds
OPDS_DEFAULT_PAGE_SIZE = 100
OPDS_MAX_PAGE_SIZE = 200
opds_response_cache = LRUCache(capacity=50)


def _opds_cache_key(key: str) -> str:
    # PSE를 받는 앱(KOReader)과 아닌 앱의 피드가 다르므로 따로 캐시한다
    return f'{key}:pse' if wants_pse_stream(request) else key


def _get_cached_opds_response(key: str):
    cached = opds_response_cache.get(_opds_cache_key(key))
    if cached is None:
        return None
    xml, timestamp = cached
    if time.time() - timestamp > OPDS_CACHE_TTL:
        return None
    return xml


def _set_cached_opds_response(key: str, xml: str):
    opds_response_cache.put(_opds_cache_key(key), (xml, time.time()))


def _get_page_params():
    return get_page_params(request.args, OPDS_DEFAULT_PAGE_SIZE, OPDS_MAX_PAGE_SIZE)


def _opds_xml(db_type: str, title: str, entries: list, is_adult: bool = False, next_link: str = None) -> str:
    search_href = '/opds/search' if not is_adult else '/opds-adult/search'
    start_href = '/opds' if not is_adult else '/opds-adult'
    return build_opds_standard_xml(
        request,
        title=title,
        entries=entries,
        start_path=start_href,
        search_path=search_href,
        next_link=next_link,
    )


def _atom_response(xml: str):
    return atom_response(xml)


# ─── 라우터 ──────────────────────────────────────────────────

@opds_bp.route('/opds', methods=['GET'])
def opds_root():
    """일반 OPDS 최상위 피드"""
    viewer, tag = _feed_viewer(is_adult=False)
    if viewer is None:
        return _unauthorized()

    cache_key = f'opds_root:general:{tag}'
    cached_xml = _get_cached_opds_response(cache_key)
    if cached_xml is not None:
        return _atom_response(cached_xml)

    libs = get_library_list('general', viewer=viewer)
    entries = [
        {'id': f"urn:library:{l['id']}", 'title': l['name'],
         'type': 'navigation', 'href': f"/opds/library/{l['id']}"}
        for l in libs
    ]
    # 신규 추가, 최근 읽은 섹션 추가
    entries.extend([
        {'id': 'urn:recently-added', 'title': '신규 추가',
         'type': 'navigation', 'href': '/opds/recently-added'},
        {'id': 'urn:recently-read', 'title': '최근 읽은 도서',
         'type': 'navigation', 'href': '/opds/recently-read'},
        {'id': 'urn:favorite', 'title': '즐겨찾기',
         'type': 'navigation', 'href': '/opds/favorite'},
    ])
    xml = _opds_xml('general', "BookOasis OPDS Catalog", entries)
    _set_cached_opds_response(cache_key, xml)
    return _atom_response(xml)


@opds_bp.route('/opds-adult', methods=['GET'])
def opds_adult_root():
    """성인 전용 OPDS 최상위 피드"""
    viewer, tag = _feed_viewer(is_adult=True)
    if viewer is None:
        return _unauthorized()

    cache_key = f'opds_root:adult:{tag}'
    cached_xml = _get_cached_opds_response(cache_key)
    if cached_xml is not None:
        return _atom_response(cached_xml)

    libs = get_library_list('adult', viewer=viewer)
    entries = [
        {'id': f"urn:adult:library:{l['id']}", 'title': l['name'],
         'type': 'navigation', 'href': f"/opds-adult/library/{l['id']}"}
        for l in libs
    ]
    # 신규 추가, 최근 읽은 섹션 추가
    entries.extend([
        {'id': 'urn:adult:recently-added', 'title': '신규 추가',
         'type': 'navigation', 'href': '/opds-adult/recently-added'},
        {'id': 'urn:adult:recently-read', 'title': '최근 읽은 도서',
         'type': 'navigation', 'href': '/opds-adult/recently-read'},
        {'id': 'urn:adult:favorite', 'title': '즐겨찾기',
         'type': 'navigation', 'href': '/opds-adult/favorite'},
    ])
    xml = _opds_xml('adult', "BookOasis Adult OPDS Catalog", entries, is_adult=True)
    _set_cached_opds_response(cache_key, xml)
    return _atom_response(xml)


@opds_bp.route('/opds/library/<int:lib_id>', methods=['GET'])
def opds_library(lib_id: int):
    viewer, tag = _feed_viewer(is_adult=False)
    if viewer is None:
        return _unauthorized()
    cache_key = f'opds_library:general:{lib_id}:{tag}'
    cached_xml = _get_cached_opds_response(cache_key)
    if cached_xml is not None:
        return _atom_response(cached_xml)

    entries = get_series_entries('general', lib_id, '/opds/series', 'general', viewer=viewer)
    if entries is None:
        return _not_found()
    xml = _opds_xml('general', "Library Series", entries)
    _set_cached_opds_response(cache_key, xml)
    return _atom_response(xml)


@opds_bp.route('/opds/adult/library/<int:lib_id>', methods=['GET'])
@opds_bp.route('/opds-adult/library/<int:lib_id>', methods=['GET'])
def opds_adult_library(lib_id: int):
    viewer, tag = _feed_viewer(is_adult=True)
    if viewer is None:
        return _unauthorized()
    cache_key = f'opds_library:adult:{lib_id}:{tag}'
    cached_xml = _get_cached_opds_response(cache_key)
    if cached_xml is not None:
        return _atom_response(cached_xml)

    entries = get_series_entries('adult', lib_id, '/opds-adult/series', 'adult', viewer=viewer)
    if entries is None:
        return _not_found()
    xml = _opds_xml('adult', "Adult Library Series", entries, is_adult=True)
    _set_cached_opds_response(cache_key, xml)
    return _atom_response(xml)


@opds_bp.route('/opds/series/<string:lib_id>/<path:series_name>', methods=['GET'])
@opds_bp.route('/opds/series/<path:series_name>', methods=['GET'])
def opds_series_books(series_name: str, lib_id: str = 'all'):
    auth_user = _get_authenticated_user(is_adult=False)
    if not auth_user:
        return _unauthorized()
    from api.opds_common.permissions import viewer_cache_tag
    viewer = feed_viewer(auth_user)
    tag = viewer_cache_tag(viewer)

    # Flask가 경로를 이미 한 번 디코딩한다 - 다시 unquote하면 '100%AB' 같은 이름이 깨진다.
    resolved_series_name = '' if series_name == '__empty_series__' else series_name
    page, page_size, offset = _get_page_params()
    cache_key = f'opds_series:general:{lib_id}:{resolved_series_name}:{page}:{page_size}:{tag}'
    cached_xml = _get_cached_opds_response(cache_key)

    entries, total = get_book_entries('general', lib_id, resolved_series_name, '/opds/download/general', 'general', limit=page_size, offset=offset, viewer=viewer)
    next_link = None
    if offset + page_size < total:
        next_link = build_external_request_url(request, {'page': page + 1, 'page_size': page_size})

    if cached_xml is None:
        xml = _opds_xml('general', f"Series: {resolved_series_name}", entries, next_link=next_link)
        _set_cached_opds_response(cache_key, xml)
    else:
        xml = cached_xml

    # 각 acquisition href에 Signed URL 토큰 주입 (캐시 후 처리 - 토큰은 동적으로 생성)
    uid = auth_user.get('id', 0)
    for entry in entries:
        if entry.get('type') == 'acquisition':
            book_id = int(entry['href'].rsplit('/', 1)[-1])
            token = _make_download_token('general', book_id, uid)
            old = f'/opds/download/general/{book_id}"'
            new = f'/opds/download/general/{book_id}?token={token}"'
            xml = xml.replace(old, new)
            # 페이지 스트리밍(OPDS-PSE) 링크도 같은 토큰 (앱이 페이지 요청에 인증을 싣지 않을 때 대비)
            pse_old = f'/opds/pse/general/{book_id}/{{pageNumber}}"'
            xml = xml.replace(pse_old, f'/opds/pse/general/{book_id}/{{pageNumber}}?token={token}"')

    return _atom_response(xml)



@opds_bp.route('/opds/adult/series/<string:lib_id>/<path:series_name>', methods=['GET'])
@opds_bp.route('/opds-adult/series/<string:lib_id>/<path:series_name>', methods=['GET'])
@opds_bp.route('/opds/adult/series/<path:series_name>', methods=['GET'])
@opds_bp.route('/opds-adult/series/<path:series_name>', methods=['GET'])
def opds_adult_series_books(series_name: str, lib_id: str = 'all'):
    viewer, tag = _feed_viewer(is_adult=True)
    if viewer is None:
        return _unauthorized()

    # Flask가 경로를 이미 한 번 디코딩한다 - 다시 unquote하면 '100%AB' 같은 이름이 깨진다.
    resolved_series_name = '' if series_name == '__empty_series__' else series_name
    page, page_size, offset = _get_page_params()
    cache_key = f'opds_series:adult:{lib_id}:{resolved_series_name}:{page}:{page_size}:{tag}'
    cached_xml = _get_cached_opds_response(cache_key)
    if cached_xml is not None:
        return _atom_response(cached_xml)

    entries, total = get_book_entries('adult', lib_id, resolved_series_name, '/opds/download/adult', 'adult', limit=page_size, offset=offset, viewer=viewer)
    next_link = None
    if offset + page_size < total:
        next_link = build_external_request_url(request, {'page': page + 1, 'page_size': page_size})
    xml = _opds_xml('adult', f"Adult Series: {resolved_series_name}", entries, is_adult=True, next_link=next_link)
    _set_cached_opds_response(cache_key, xml)
    return _atom_response(xml)


@opds_bp.route('/opds/recently-added', methods=['GET'])
def opds_recently_added():
    """신규 추가 도서 목록 (일반)"""
    viewer, tag = _feed_viewer(is_adult=False)
    if viewer is None:
        return _unauthorized()
    cache_key = f'opds_recently_added:general:{tag}'
    cached_xml = _get_cached_opds_response(cache_key)
    if cached_xml is not None:
        return _atom_response(cached_xml)

    entries = get_recently_added_entries('general', '/opds/download/general', 'general', viewer=viewer)
    xml = _opds_xml('general', "신규 추가", entries)
    _set_cached_opds_response(cache_key, xml)
    return _atom_response(xml)


@opds_bp.route('/opds/recently-read', methods=['GET'])
def opds_recently_read():
    """최근 읽은 도서 목록 (일반)"""
    user = _get_authenticated_user(is_adult=False)
    if not user:
        return _unauthorized()
    cache_key = f"opds_recently_read:general:{user['id']}"
    cached_xml = _get_cached_opds_response(cache_key)
    if cached_xml is not None:
        return _atom_response(cached_xml)

    entries = get_recently_read_entries('general', '/opds/download/general', 'general', user_id=user['id'], viewer=feed_viewer(user))
    xml = _opds_xml('general', "최근 읽은 도서", entries)
    _set_cached_opds_response(cache_key, xml)
    return _atom_response(xml)


@opds_bp.route('/opds/favorite', methods=['GET'])
def opds_favorite():
    """즐겨찾기 도서 목록 (일반)"""
    user = _get_authenticated_user(is_adult=False)
    if not user:
        return _unauthorized()
    cache_key = f"opds_favorite:general:{user['id']}"
    cached_xml = _get_cached_opds_response(cache_key)
    if cached_xml is not None:
        return _atom_response(cached_xml)

    entries = get_favorite_entries('general', '/opds/download/general', 'general', user_id=user['id'], viewer=feed_viewer(user))
    xml = _opds_xml('general', "즐겨찾기", entries)
    _set_cached_opds_response(cache_key, xml)
    return _atom_response(xml)


@opds_bp.route('/opds/adult/recently-added', methods=['GET'])
@opds_bp.route('/opds-adult/recently-added', methods=['GET'])
def opds_adult_recently_added():
    """신규 추가 도서 목록 (성인)"""
    viewer, tag = _feed_viewer(is_adult=True)
    if viewer is None:
        return _unauthorized()
    cache_key = f'opds_recently_added:adult:{tag}'
    cached_xml = _get_cached_opds_response(cache_key)
    if cached_xml is not None:
        return _atom_response(cached_xml)

    entries = get_recently_added_entries('adult', '/opds/download/adult', 'adult', viewer=viewer)
    xml = _opds_xml('adult', "신규 추가", entries, is_adult=True)
    _set_cached_opds_response(cache_key, xml)
    return _atom_response(xml)


@opds_bp.route('/opds/adult/recently-read', methods=['GET'])
@opds_bp.route('/opds-adult/recently-read', methods=['GET'])
def opds_adult_recently_read():
    """최근 읽은 도서 목록 (성인)"""
    user = _get_authenticated_user(is_adult=True)
    if not user:
        return _unauthorized()
    cache_key = f"opds_recently_read:adult:{user['id']}"
    cached_xml = _get_cached_opds_response(cache_key)
    if cached_xml is not None:
        return _atom_response(cached_xml)

    entries = get_recently_read_entries('adult', '/opds/download/adult', 'adult', user_id=user['id'], viewer=feed_viewer(user))
    xml = _opds_xml('adult', "최근 읽은 도서", entries, is_adult=True)
    _set_cached_opds_response(cache_key, xml)
    return _atom_response(xml)


@opds_bp.route('/opds/adult/favorite', methods=['GET'])
@opds_bp.route('/opds-adult/favorite', methods=['GET'])
def opds_adult_favorite():
    """즐겨찾기 도서 목록 (성인)"""
    user = _get_authenticated_user(is_adult=True)
    if not user:
        return _unauthorized()
    cache_key = f"opds_favorite:adult:{user['id']}"
    cached_xml = _get_cached_opds_response(cache_key)
    if cached_xml is not None:
        return _atom_response(cached_xml)

    entries = get_favorite_entries('adult', '/opds/download/adult', 'adult', user_id=user['id'], viewer=feed_viewer(user))
    xml = _opds_xml('adult', "즐겨찾기", entries, is_adult=True)
    _set_cached_opds_response(cache_key, xml)
    return _atom_response(xml)


def _download_token_user_id(db_type: str, book_id: int, token: str):
    """검증된 다운로드 토큰에 든 사용자 id (실패하면 None)."""
    if not token or not _verify_download_token(db_type, book_id, token):
        return None
    try:
        return int(token.rsplit(':', 1)[-1])
    except (TypeError, ValueError):
        return None


@opds_bp.route('/opds/pse/<string:db_type>/<int:book_id>/<int:page>', methods=['GET'])
def opds_pse_page(db_type: str, book_id: int, page: int):
    """OPDS-PSE 페이지 스트리밍: 만화 한 페이지 이미지 (page는 0부터). KOReader 등이 내려받지 않고 볼 때 쓴다.
    웹 뷰어와 같은 추출 경로를 쓰며, 페이지를 보면 그 사용자의 읽은 위치도 기록된다."""
    if db_type not in ('general', 'adult'):
        return jsonify({'error': _t('api.err_book_not_found')}), 404
    auth_user = _get_authenticated_user(is_adult=(db_type == 'adult'))
    if auth_user:
        user_id, role = auth_user.get('id', 0), auth_user.get('role')
    else:
        user_id = _download_token_user_id(db_type, book_id, request.args.get('token', ''))
        if user_id is None:
            return _unauthorized()
        # The token only proves who it was issued to - check that user's current permissions.
        from api.opds_common.permissions import load_user
        token_user = load_user(user_id)
        if not token_user:
            return _unauthorized()
        role = token_user.get('role')

    # Page streaming is viewing, not downloading: category + rating like the web viewer, no download permission.
    from api.opds_common.permissions import refusal
    refused = refusal(db_type, book_id, {'id': user_id, 'role': role}, need_download=False, check_category=False)
    if refused:
        print(f"[OPDS] pse refused book={db_type}/{book_id} user_id={user_id} reason={refused[0]}")
        if refused[0] == 'not_found':
            return jsonify({'error': _t('api.err_book_not_found')}), 404
        return jsonify({'error': _t('api.err_no_rating_access')}), 403

    from services.app_opds_viewer_service import get_stream_page
    result = get_stream_page(db_type, book_id, max(0, int(page)), user_id=user_id, role=role)
    if result['status'] == 'book_not_found':
        return jsonify({'error': _t('api.err_book_not_found')}), 404
    if result['status'] != 'ok':
        return jsonify({'error': _t('api.err_extract_page')}), 400
    res = Response(result['img_data'], mimetype=result['mime_type'])
    res.headers['Cache-Control'] = 'private, max-age=86400'
    return res


@opds_bp.route('/opds/download/<string:db_type>/<int:book_id>', methods=['GET'])
def opds_download_book(db_type: str, book_id: int):
    """외부 뷰어 앱이 직접 파일을 다운로드하는 엔드포인트 (상세 디버그 로깅 포함)"""
    import time
    import traceback
    start_t = time.time()
    print(f"[OPDS-Debug] 📥 /opds/download start - db_type={db_type}, book_id={book_id}")

    is_adult = (db_type == 'adult')
    auth_user = _get_authenticated_user(is_adult=is_adult)
    if not auth_user:
        # Basic Auth/세션 실패 시 → Signed URL 토큰으로 2차 검증
        # (Moon+ Reader가 다운로드 확인 후 재요청 시 인증 정보 없이 보내는 문제 해결)
        token_uid = _download_token_user_id(db_type, book_id, request.args.get('token', ''))
        from api.opds_common.permissions import load_user
        token_user = load_user(token_uid) if token_uid is not None else None
        if token_user:
            print(f"[OPDS-Debug] 🔑 Token authenticated - db_type={db_type}, book_id={book_id}, user_id={token_uid}")
            auth_user = {'id': token_user['id'], 'username': token_user.get('username'), 'role': token_user.get('role')}
        else:
            print(f"[OPDS-Debug] ❌ Authentication failed (returning 401) - db_type={db_type}, book_id={book_id}")
            return _unauthorized()

    # Same rules as the web download: category permission, download permission, content rating.
    from api.opds_common.permissions import refusal
    refused = refusal(db_type, book_id, auth_user, need_download=True, check_category=True)
    if refused:
        print(f"[OPDS] download refused book={db_type}/{book_id} user={auth_user.get('username')} reason={refused[0]}")
        if refused[0] == 'not_found':
            return jsonify({'error': _t('api.err_book_not_found')}), 404
        if refused[0] == 'no_download_access':
            return jsonify({'error': _t('api.err_no_download_access')}), 403
        return jsonify({'error': _t('api.err_no_rating_access')}), 403

    try:
        from repositories.book_repository import BookRepository
        row = BookRepository.get_book_basic_info(db_type, book_id)
    except Exception as db_err:
        print(f"[OPDS-Debug] ❌ DB lookup error: {db_err}\n{traceback.format_exc()}")
        return jsonify({'error': str(db_err)}), 500

    if not row:
        print(f"[OPDS-Debug] ❌ Book not found in DB (404) - book_id={book_id}")
        return jsonify({'error': _t('api.err_book_not_found')}), 404

    file_path = row['file_path']
    file_exists = os.path.exists(file_path)
    file_size_mb = (os.path.getsize(file_path) / (1024 * 1024)) if file_exists else 0
    print(f"[OPDS-Debug] 🔍 DB lookup ok - file_path='{file_path}', exists={file_exists}, size={file_size_mb:.2f}MB")

    if not file_exists:
        print(f"[OPDS-Debug] ❌ File not found on disk (404) - '{file_path}'")
        return jsonify({'error': _t('api.err_file_not_found')}), 404

    from services.opds_service import _guess_mime_type
    import urllib.parse
    import re

    mime_type = _guess_mime_type(file_path)
    filename = os.path.basename(file_path)
    ext = os.path.splitext(filename)[1].lower()

    # HTTP 헤더 불안전 문자 제거 (#?'"등)
    safe_filename = re.sub(r'[#?\"\'\r\n]', '_', filename)

    # .zip → .cbz 로 제공: Moon+ Reader가 .zip을 텍스트 뷰어로 열고 .cbz는 이미지 뷰어로 열기 때문
    if ext == '.zip':
        safe_filename = os.path.splitext(safe_filename)[0] + '.cbz'

    # filename= 파라미터: ASCII 전용 (한글이 있으면 Cloudflare 502 발생)
    # 한글 언더바 나열보다 book_id 기반 단순 이름이 훨씬 명확함
    dl_ext = os.path.splitext(safe_filename)[1] or '.zip'
    ascii_filename = f"book_{book_id}{dl_ext}"

    # filename*= 파라미터: UTF-8 RFC 5987 인코딩 (한글 원본 파일명, 앱에서 표시용)
    encoded_filename = urllib.parse.quote(safe_filename, safe='')

    # ETag: 파일 stat 기반 순수 ASCII hex 해시 (한글/특수문자 포함 방지)
    try:
        st = os.stat(file_path)
        etag_raw = f"{st.st_size}:{st.st_mtime_ns}"
        etag_value = hashlib.md5(etag_raw.encode()).hexdigest()
    except Exception:
        etag_value = None

    # KOReader 진행 동기화(kosync)용 문서 id(partial MD5)를 백그라운드로 계산해 이 도서와 이어 둔다.
    # 앱이 지금 파일 전체를 내려받으므로 원격 드라이브 추가 부담이 없다.
    try:
        from services.kosync_service import remember_document_async
        remember_document_async(db_type, book_id, file_path)
    except Exception as kosync_err:
        print(f"[OPDS-Debug] kosync document digest skipped: {kosync_err}")

    print(f"[OPDS-Debug] 🚀 Preparing file transfer - mime_type={mime_type}, raw_filename='{filename}', ascii_filename='{ascii_filename}'")
    try:
        # download_name=ascii_filename: Flask Content-Disposition에 ASCII만 포함 (한글/# 방지)
        # etag=False: Flask 자동 ETag 비활성화 (파일 경로 기반 ETag에 한글 포함 방지)
        response = send_file(
            file_path,
            mimetype=mime_type,
            conditional=False,
            etag=False,
            as_attachment=False,
            download_name=ascii_filename,
        )
        print(f"[OPDS-Debug] ✅ send_file created (took {(time.time() - start_t)*1000:.1f}ms)")
    except Exception as sf_err:
        print(f"[OPDS-Debug] ⚠️ send_file failed -> stream_file_safely fallback: {sf_err}\n{traceback.format_exc()}")
        from utils.safe_file_response import stream_file_safely
        response = stream_file_safely(file_path, mimetype=mime_type, chunk_size=4096 * 1024)

    response.headers['Content-Type'] = f"{mime_type}; charset=utf-8" if mime_type.startswith('text/') else mime_type
    # Content-Disposition:
    #   filename=     → 순수 ASCII (Cloudflare 호환, RFC 6266)
    #   filename*=    → UTF-8 RFC 5987 인코딩 (한글 파일명, Moon+ Reader 표시용)
    response.headers['Content-Disposition'] = (
        f"inline; filename=\"{ascii_filename}\"; filename*=UTF-8''{encoded_filename}"
    )

    # ETag: 순수 ASCII hex (한글/특수문자 없음) → Cloudflare 502 방지
    if etag_value:
        response.headers['ETag'] = f'"{etag_value}"'
    response.headers['X-Accel-Buffering'] = 'no'
    response.headers['Cache-Control'] = 'no-cache, no-store, must-revalidate'
    return response




@opds_bp.route('/opds/search', methods=['GET'])
def opds_search():
    query = request.args.get('q') or request.args.get('query') or request.args.get('searchTerm') or request.args.get('searchTerms') or request.args.get('keywords') or ''

    if not query:
        # OpenSearch Description 문서: 인증 없이 허용
        # (OPDS 앱들은 스펙 탐색 단계에서 인증 전에 description을 먼저 요청하는 것이 표준 동작)
        base_url = get_external_base_url(request)
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/">
  <ShortName>BookOasis</ShortName>
  <Description>Search BookOasis Catalog</Description>
  <InputEncoding>UTF-8</InputEncoding>
  <OutputEncoding>UTF-8</OutputEncoding>
  <Url type="application/atom+xml;profile=opds-catalog" template="{base_url}/opds/search?q={{searchTerms}}"/>
  <Url type="application/atom+xml" template="{base_url}/opds/search?q={{searchTerms}}"/>
</OpenSearchDescription>"""
        return Response(xml, mimetype='application/opensearchdescription+xml; charset=utf-8')

    # 실제 검색 요청: 인증 필요
    auth_user = _get_authenticated_user(is_adult=False)
    if not auth_user:
        return _unauthorized()

    page, page_size, offset = _get_page_params()
    entries, total = search_books_entries(
        'general', query, '/opds/download/general', 'general',
        limit=page_size, offset=offset,
        user_id=auth_user['id'], role=auth_user['role'], viewer=feed_viewer(auth_user)
    )
    
    next_link = None
    if offset + page_size < total:
        next_link = build_external_request_url(request, {'q': query, 'page': page + 1, 'page_size': page_size})
        
    xml = _opds_xml('general', f"검색 결과: {query}", entries, next_link=next_link)
    return _atom_response(xml)


@opds_bp.route('/opds-adult/search', methods=['GET'])
def opds_adult_search():
    query = request.args.get('q') or request.args.get('query') or request.args.get('searchTerm') or request.args.get('searchTerms') or request.args.get('keywords') or ''

    if not query:
        # OpenSearch Description 문서: 인증 없이 허용
        base_url = get_external_base_url(request)
        xml = f"""<?xml version="1.0" encoding="UTF-8"?>
<OpenSearchDescription xmlns="http://a9.com/-/spec/opensearch/1.1/">
  <ShortName>BookOasis Adult</ShortName>
  <Description>Search BookOasis Adult Catalog</Description>
  <InputEncoding>UTF-8</InputEncoding>
  <OutputEncoding>UTF-8</OutputEncoding>
  <Url type="application/atom+xml;profile=opds-catalog" template="{base_url}/opds-adult/search?q={{searchTerms}}"/>
  <Url type="application/atom+xml" template="{base_url}/opds-adult/search?q={{searchTerms}}"/>
</OpenSearchDescription>"""
        return Response(xml, mimetype='application/opensearchdescription+xml; charset=utf-8')

    # 실제 검색 요청: 인증 필요 (성인 admin 권한)
    auth_user = _get_authenticated_user(is_adult=True)
    if not auth_user:
        return _unauthorized()

    page, page_size, offset = _get_page_params()
    entries, total = search_books_entries(
        'adult', query, '/opds/download/adult', 'adult',
        limit=page_size, offset=offset,
        user_id=auth_user['id'], role=auth_user['role'], viewer=feed_viewer(auth_user)
    )
    
    next_link = None
    if offset + page_size < total:
        next_link = build_external_request_url(request, {'q': query, 'page': page + 1, 'page_size': page_size})
        
    xml = _opds_xml('adult', f"성인 검색 결과: {query}", entries, is_adult=True, next_link=next_link)
    return _atom_response(xml)

