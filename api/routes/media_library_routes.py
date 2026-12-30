# -*- coding: utf-8 -*-
import sqlite3
import time
from flask import Blueprint, request, jsonify, session
from api.helpers.route_helpers import error_response, current_user_id

from services.category_service import CategoryService
from services.series_service import SeriesService
from services.book_detail_service import BookDetailService
from services.book_info_service import BookInfoService
from services.reading_history_service import ReadingHistoryService
from services.library_service import LibraryService
from services.recommendation_service import RecommendationService
from api.auth import login_required, check_adult_permission
from utils.i18n import _t

media_library_routes_bp = Blueprint('media_library_browse_routes', __name__)


def _parse_csv_filter_values(raw_value):
    if not raw_value:
        return []
    values = []
    for token in str(raw_value).split(','):
        normalized = token.strip()
        if normalized:
            values.append(normalized)
    return values

# 카테고리 편집에만 쓰는 서버 설정값. rclone_rc_url에는 id:password가 들어갈 수 있다.
_ADMIN_ONLY_LIBRARY_FIELDS = ('physical_path', 'rclone_rc_url', 'gdrive_copy_remote', 'gdrive_view_local_mirror_path')


@media_library_routes_bp.route('/api/media/libraries', methods=['GET'])
@login_required
def get_media_libraries():
    """라이브러리 카테고리 목록 조회"""
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    try:
        user_id = session.get('user_id')
        role = session.get('role')
        libraries = CategoryService.get_libraries(db_type, user_id=user_id, role=role)
        if role != 'admin':
            # 외부 앱이 키가 있다고 보고 읽을 수 있어 키는 남기고 값만 비운다
            blank = dict.fromkeys(_ADMIN_ONLY_LIBRARY_FIELDS, '')
            libraries = [{**library, **blank} for library in libraries]
        visible_group_ids = {library.get('group_id') for library in libraries if library.get('group_id') is not None}
        groups = [
            group for group in CategoryService.get_library_groups(db_type)
            if role == 'admin' or group.get('id') in visible_group_ids
        ]
        try:
            kinds = CategoryService.get_library_kinds(db_type)
        except Exception as kinds_error:
            # 속성 테이블이 아직 없는 DB(업그레이드 직후 마이그레이션 전)에서도 카테고리 목록은 보여야 한다.
            print(f"[Libraries] Failed to load category kinds (using an empty list): {kinds_error}")
            kinds = []
        return jsonify({'success': True, 'libraries': libraries, 'groups': groups, 'kinds': kinds})
    except sqlite3.OperationalError as e:
        msg = str(e)
        lock_like = ('locked' in msg.lower()) or ('pool exhausted' in msg.lower()) or ('timeout waiting for connection' in msg.lower())
        if lock_like:
            return jsonify({
                'success': True,
                'libraries': [],
                'degraded': True,
                'warning': 'DB가 일시적으로 혼잡합니다. 잠시 후 자동 재시도하거나 새로고침 해주세요.'
            })
        return jsonify({'success': False, 'error': msg}), 500
    except Exception as e:
        return error_response(e)

@media_library_routes_bp.route('/api/media/list', methods=['GET'])
@login_required
def get_media_list():
    """도서 보관함 시리즈 목록 조회 (무한 스크롤 페이지네이션 + 서버 검색)"""
    t_start = time.perf_counter()
    db_type    = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    library_id = request.args.get('library_id')
    search_query = request.args.get('search', '').strip()
    sort = request.args.get('sort', 'asc').strip().lower()
    genre_filters = _parse_csv_filter_values(request.args.get('genres', ''))
    tag_filters = _parse_csv_filter_values(request.args.get('tags', ''))
    filter_mode = 'or' if request.args.get('filter_mode', '').strip().lower() == 'or' else 'and'
    group_by = request.args.get('group_by', '').strip()
    author_key = request.args.get('author_key', '').strip()
    read_filter = request.args.get('read_filter', '').strip().lower()
    # 목록에선 has_metadata를 기본 미계산(null) - 대형 카테고리에서 수 초가 걸리는 비용이라 플러그인 등이 명시적으로 요청할 때만 계산한다.
    include_has_metadata = request.args.get('include_has_metadata', '').strip().lower() in ('1', 'true', 'yes')
    user_id = session.get('user_id')
    role = session.get('role')
    try:
        page  = int(request.args.get('page', 1))
        limit = int(request.args.get('limit', 30))
    except ValueError:
        page, limit = 1, 30

    try:
        series_list, has_more = SeriesService.get_books_list(
            db_type,
            library_id,
            page,
            limit,
            search_query,
            sort,
            genre_filters=genre_filters,
            tag_filters=tag_filters,
            filter_mode=filter_mode,
            user_id=user_id,
            role=role,
            group_by=group_by,
            author_key=author_key,
            include_has_metadata=include_has_metadata,
            return_has_more=True,
            read_filter=read_filter,
        )
        if has_more:
            series_list = series_list[:limit]
        series_list = SeriesService.annotate_recent_additions(db_type, series_list)
        t_end = time.perf_counter()
        print(f"[API-PROFILE] GET /api/media/list (type={db_type}, lib={library_id}, page={page}) -> TOTAL HTTP RESPONSE: {(t_end - t_start)*1000:.1f}ms")
        return jsonify({'success': True, 'series': series_list, 'has_more': has_more})
    except Exception as e:
        err_msg = str(e)
        if 'malformed' in err_msg.lower() or 'locked' in err_msg.lower():
            err_msg = '스캔 작업으로 데이터베이스가 잠시 바쁩니다. 잠시 후 다시 시도해 주세요.'
        return jsonify({'success': False, 'error': err_msg}), 500

@media_library_routes_bp.route('/api/media/search/overlay', methods=['GET'])
@login_required
def get_media_search_overlay():
    """Ctrl+Enter 검색 오버레이: 제목/주제/회차별 매칭 결과를 한 번에 반환"""
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    library_id = request.args.get('library_id')
    query = request.args.get('q', '').strip()
    try:
        result = SeriesService.search_overlay(
            db_type, library_id, query,
            user_id=session.get('user_id'), role=session.get('role')
        )
        return jsonify({'success': True, **result})
    except Exception as e:
        return error_response(e)

@media_library_routes_bp.route('/api/media/list/jump', methods=['GET'])
@login_required
def get_media_list_jump_position():
    """초성(가나다) 바로가기: 대상 글자로 시작하는 첫 항목의 페이지/오프셋을 계산해 반환"""
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    library_id = request.args.get('library_id')
    search_query = request.args.get('search', '').strip()
    sort = request.args.get('sort', 'asc').strip().lower()
    target_char = request.args.get('char', '').strip()
    genre_filters = _parse_csv_filter_values(request.args.get('genres', ''))
    tag_filters = _parse_csv_filter_values(request.args.get('tags', ''))
    filter_mode = 'or' if request.args.get('filter_mode', '').strip().lower() == 'or' else 'and'
    user_id = session.get('user_id')
    role = session.get('role')
    try:
        limit = int(request.args.get('limit', 30))
    except ValueError:
        limit = 30

    if not target_char:
        return jsonify({'success': False, 'error': 'char is required'}), 400

    try:
        result = SeriesService.find_jump_position(
            db_type,
            library_id,
            search_query,
            sort,
            target_char,
            limit,
            genre_filters=genre_filters,
            tag_filters=tag_filters,
            filter_mode=filter_mode,
            user_id=user_id,
            role=role,
            read_filter=request.args.get('read_filter', '').strip().lower(),
            group_by=request.args.get('group_by', '').strip(),
            author_key=request.args.get('author_key', '').strip(),
        )
        return jsonify({'success': True, **result})
    except Exception as e:
        return error_response(e)

@media_library_routes_bp.route('/api/media/list-totals', methods=['GET'])
@login_required
def get_media_list_totals():
    """현재 목록 조건의 전체 시리즈/권 수를 목록 페이지 조회와 분리해 반환합니다."""
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    library_id = request.args.get('library_id')
    search_query = request.args.get('search', '').strip()
    genre_filters = _parse_csv_filter_values(request.args.get('genres', ''))
    tag_filters = _parse_csv_filter_values(request.args.get('tags', ''))
    filter_mode = 'or' if request.args.get('filter_mode', '').strip().lower() == 'or' else 'and'
    try:
        totals = SeriesService.get_books_totals(
            db_type,
            library_id,
            search_query=search_query,
            genre_filters=genre_filters,
            tag_filters=tag_filters,
            filter_mode=filter_mode,
            user_id=session.get('user_id'),
            role=session.get('role'),
            read_filter=request.args.get('read_filter', '').strip().lower(),
        )
        return jsonify({'success': True, **totals})
    except Exception as error:
        return error_response(error)

@media_library_routes_bp.route('/api/media/all-list', methods=['GET'])
@login_required
def get_media_all_list():
    """Kavita 방식의 선로드를 위해 특정 라이브러리의 전체 시리즈 목록을 페이징 없이 경량 조회"""
    t_start = time.perf_counter()
    db_type    = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    library_id = request.args.get('library_id')
    user_id = current_user_id()
    role = session.get('role')
    try:
        series_list = SeriesService.get_all_books_list(
            db_type,
            library_id,
            user_id=user_id,
            role=role
        )
        t_end = time.perf_counter()
        print(f"[API-PROFILE] GET /api/media/all-list (type={db_type}, lib={library_id}) -> TOTAL HTTP RESPONSE: {(t_end - t_start)*1000:.1f}ms")
        return jsonify({'success': True, 'series': series_list})
    except Exception as e:
        return error_response(e)

@media_library_routes_bp.route('/api/media/detail', methods=['GET'])
@login_required
def get_media_detail():
    """특정 시리즈 상세 정보 및 단행본 목록 조회"""
    db_type     = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    series_name = request.args.get('series', '')
    library_id  = request.args.get('library_id', 'all')
    representative_book_id = request.args.get('representative_book_id')
    user_id     = current_user_id()
    role        = session.get('role')

    try:
        meta, books_list = BookDetailService.get_media_detail(
            db_type,
            series_name,
            library_id,
            user_id=user_id,
            role=role,
            representative_book_id=representative_book_id
        )
        return jsonify({'success': True, 'meta': meta, 'books': books_list})
    except Exception as e:
        return error_response(e)

@media_library_routes_bp.route('/api/media/card-info', methods=['GET'])
@login_required
def get_media_card_info():
    """그리드 카드 '...' 아이콘 클릭 시 표시할 읽기전용 정보(제목/실제경로/도서 수/파일 크기) 조회"""
    # 서버 파일 경로가 노출되므로 관리자 전용
    if session.get('role') != 'admin':
        return jsonify({'success': False, 'error': 'admin only'}), 403
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    book_id = request.args.get('book_id')
    series_name = request.args.get('series_name', '')
    library_id = request.args.get('library_id')

    try:
        book_id = int(book_id) if book_id else None
    except (TypeError, ValueError):
        book_id = None
    try:
        library_id = int(library_id) if library_id else None
    except (TypeError, ValueError):
        library_id = None

    try:
        info = BookInfoService.get_card_summary(db_type, book_id=book_id, series_name=series_name, library_id=library_id)
        if not info:
            return jsonify({'success': False, 'error': '정보를 찾을 수 없습니다.'}), 404
        return jsonify({'success': True, **info})
    except Exception as e:
        return error_response(e)

@media_library_routes_bp.route('/api/media/tags', methods=['GET'])
@login_required
def get_media_tags():
    """도서 보관함의 전체 유니크 태그 목록 조회"""
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    library_id = request.args.get('library_id')
    
    try:
        tags = LibraryService.get_media_tags(
            db_type, library_id, viewer={'user_id': session.get('user_id'), 'role': session.get('role')})
        return jsonify({'success': True, 'tags': tags})
    except Exception as e:
        return error_response(e)

@media_library_routes_bp.route('/api/media/genres', methods=['GET'])
@login_required
def get_media_genres():
    """도서 보관함의 전체 유니크 장르 목록 조회"""
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    library_id = request.args.get('library_id')
    
    try:
        genres = LibraryService.get_media_genres(
            db_type, library_id, viewer={'user_id': session.get('user_id'), 'role': session.get('role')})
        return jsonify({'success': True, 'genres': genres})
    except Exception as e:
        return error_response(e)

@media_library_routes_bp.route('/api/media/history', methods=['GET'])
@login_required
def get_media_history():
    """최근 읽은 도서 히스토리 (최대 20건)"""
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    user_id = current_user_id()
    try:
        history = ReadingHistoryService.get_history(db_type, user_id=user_id)
        return jsonify({'success': True, 'books': history})
    except Exception as e:
        return error_response(e)

@media_library_routes_bp.route('/api/media/recommendations', methods=['GET'])
@login_required
def get_smart_recommendations():
    """읽은 시리즈 기준 장르/태그 겹침 스마트 추천"""
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    series_name = request.args.get('series_name')
    library_id = request.args.get('library_id')
    if not series_name:
        return jsonify({'success': False, 'error': 'series_name is required'}), 400
    user_id = current_user_id()
    try:
        data = RecommendationService.get_similar_series(db_type, series_name, library_id, user_id=user_id, role=session.get('role'))
        return jsonify({'success': True, **data})
    except Exception as e:
        return error_response(e)

@media_library_routes_bp.route('/api/media/recently-added', methods=['GET'])
@login_required
def get_media_recently_added():
    """신규 추가 도서 (최대 20건)"""
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    try:
        user_id = session.get('user_id')
        role = session.get('role')
        books = ReadingHistoryService.get_recently_added(db_type, user_id=user_id, role=role)
        return jsonify({'success': True, 'books': books})
    except Exception as e:
        return error_response(e)

@media_library_routes_bp.route('/api/category/test-gdrive-links', methods=['POST'])
@login_required
def test_gdrive_links_api():
    """구글 드라이브 공유 링크 테스트 엔드포인트"""
    data = request.get_json() or {}
    links = data.get('links', '')
    if not links.strip():
        return jsonify({'success': False, 'error': '테스트할 구글 드라이브 공유 링크를 입력해 주세요.'})
    
    import re
    folder_ids = []
    for line in links.splitlines():
        line = line.strip()
        if not line:
            continue
        match = re.search(r'folders/([a-zA-Z0-9_-]+)', line)
        if match:
            folder_ids.append(match.group(1))
        elif re.match(r'^[a-zA-Z0-9_-]{20,}$', line):
            folder_ids.append(line)
            
    if not folder_ids:
        return jsonify({'success': False, 'error': '유효한 구글 드라이브 폴더 링크나 ID를 찾지 못했습니다.'})
        
    return jsonify({
        'success': True,
        'message': f'{len(folder_ids)}개의 구글 드라이브 공유 폴더 ID가 감지되었습니다. (정상 감지)'
    })
