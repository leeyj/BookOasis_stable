# -*- coding: utf-8 -*-
import os
import mimetypes
from flask import Blueprint, request, jsonify, session, send_file
from api.helpers.route_helpers import error_response, current_user_id

from services.book_service import BookService
from services.book_detail_service import BookDetailService
from services.metadata_service import MetadataService
from services.book_info_service import BookInfoService
from api.opds_common.permissions import can_see_book
from api.auth import login_required, check_adult_permission, check_download_permission, check_book_rating_permission, admin_required
from utils.i18n import _t

book_routes_bp = Blueprint('media_book_routes', __name__)

@book_routes_bp.route('/api/media/detail/edit', methods=['POST'])
@admin_required
def edit_media_detail():
    """시리즈 메타정보 수동 수정 및 표지 업로드"""
    db_type     = request.form.get('type', 'general')
    series_name  = request.form.get('series', '').strip()
    series_alias = request.form.get('series_alias', '').strip()
    author      = request.form.get('author', '').strip()
    isbn        = request.form.get('isbn', '').strip()
    publisher   = request.form.get('publisher', '').strip()
    summary     = request.form.get('summary', '').strip()
    link        = request.form.get('link', '').strip()
    genre       = request.form.get('genre', '').strip()
    tags        = request.form.get('tags', '').strip()
    books_lv    = request.form.get('books_lv', '').strip()
    cover_file  = request.files.get('cover_image')
    audiobook_id = request.form.get('audiobook_id', '').strip()
    library_id  = request.form.get('library_id', '').strip()

    if not series_name:
        return jsonify({'success': False, 'error': _t('api.err_series_name_required')}), 400

    from services.content_rating_service import ALLOWED_BOOKS_LV_VALUES
    if books_lv and books_lv not in ALLOWED_BOOKS_LV_VALUES:
        return jsonify({'success': False, 'error': _t('api.err_invalid_books_lv')}), 400

    try:
        success, message = BookDetailService.update_media_detail(
            db_type=db_type,
            series_name=series_name,
            author=author,
            isbn=isbn,
            publisher=publisher,
            summary=summary,
            link=link,
            genre=genre,
            tags=tags,
            cover_file=cover_file,
            series_alias=series_alias,
            books_lv=books_lv or None,
            audiobook_id=int(audiobook_id) if audiobook_id.isdigit() else None,
            library_id=int(library_id) if library_id.isdigit() else None,
        )
        if success:
            try:
                from utils.redis_helper import redis_delete_pattern
                redis_delete_pattern(f"cache:history*:{db_type}:*")
                redis_delete_pattern(f"cache:recent_added*:{db_type}:*")
            except Exception:
                pass
        return jsonify({'success': success, 'message': message if success else None, 'error': message if not success else None})
    except Exception as e:
        return error_response(e)

@book_routes_bp.route('/api/media/series/alias', methods=['POST', 'PATCH'])
@admin_required
def update_series_alias():
    """시리즈 전용 표시 별칭(series_alias) 수정 API"""
    data = request.get_json(silent=True) or request.form
    db_type      = data.get('type', 'general')
    series_name  = data.get('series', '').strip()
    series_alias = data.get('series_alias', '').strip()

    if not series_name:
        return jsonify({'success': False, 'error': _t('api.err_series_name_required')}), 400

    try:
        from repositories.book_repository import BookRepository
        BookRepository.update_series_alias(db_type, series_name, series_alias)
        try:
            from utils.redis_helper import redis_delete_pattern
            redis_delete_pattern(f"cache:history*:{db_type}:*")
            redis_delete_pattern(f"cache:recent_added*:{db_type}:*")
        except Exception:
            pass
        return jsonify({'success': True, 'message': f'"{series_name}" 시리즈 별칭이 수정되었습니다.', 'series_alias': series_alias})
    except Exception as e:
        return error_response(e)

@book_routes_bp.route('/api/media/books/<int:book_id>/alias', methods=['POST', 'PATCH'])
@admin_required
def update_book_alias(book_id):
    """단일 권수/도서 전용 표시 별칭(title_alias) 수정 API"""
    data = request.get_json(silent=True) or request.form
    db_type     = data.get('type', 'general')
    title_alias = data.get('title_alias', '').strip()

    try:
        from repositories.book_repository import BookRepository
        BookRepository.update_book_alias(db_type, book_id, title_alias)
        try:
            from utils.redis_helper import redis_delete_pattern
            redis_delete_pattern(f"cache:history*:{db_type}:*")
            redis_delete_pattern(f"cache:recent_added*:{db_type}:*")
        except Exception:
            pass
        return jsonify({'success': True, 'message': f'도서(ID: {book_id}) 별칭이 수정되었습니다.', 'title_alias': title_alias})
    except Exception as e:
        return error_response(e)

@book_routes_bp.route('/api/media/meta/recommend', methods=['GET'])
@login_required
def get_media_meta_recommend():
    """상세 설명이 비어있을 때, 유사한 시리즈 이름을 가진 메타데이터 추천"""
    db_type     = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    series_name = request.args.get('series', '')
    
    if not series_name:
        return jsonify({'success': False, 'error': _t('api.err_series_name_missing')}), 400
        
    try:
        recommends = MetadataService.get_meta_recommend(
            db_type, series_name, viewer={'user_id': session.get('user_id'), 'role': session.get('role')})
        return jsonify({'success': True, 'recommends': recommends})
    except Exception as e:
        return error_response(e)

@book_routes_bp.route('/api/media/meta/copy', methods=['POST'])
@admin_required
def copy_media_metadata():
    """추천받은 메타데이터(저자, 출판사, 줄거리 등)를 지정 도서 시리즈에 수동으로 복사 복원"""
    db_type       = request.form.get('type', 'general')
    target_series = request.form.get('target_series', '').strip()
    target_lib_id = request.form.get('target_library_id', '').strip()
    source_book_id = request.form.get('source_book_id', '').strip()
    
    if not target_series or not target_lib_id or not source_book_id:
        return jsonify({'success': False, 'error': _t('api.err_missing_params')}), 400
        
    try:
        success, message = MetadataService.copy_metadata(db_type, target_series, target_lib_id, source_book_id)
        if success:
            return jsonify({'success': True, 'message': message})
        else:
            return jsonify({'success': False, 'error': message}), 404
    except Exception as e:
        return error_response(e)

@book_routes_bp.route('/api/media/next-book', methods=['GET'])
@login_required
def get_next_book_api():
    """시리즈 내 다음 도서 권 정보 조회 API"""
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    book_id = request.args.get('book_id')
    user_id = current_user_id()
    
    if not book_id:
        return jsonify({'success': False, 'error': _t('api.err_book_id_missing')}), 400
        
    try:
        try:
            visible = can_see_book(db_type, book_id, session.get('user_id'), session.get('role'))
        except ValueError:  # 숫자가 아닌 book_id
            visible = False
        # 권한 없는 책도 없는 책과 똑같이 '다음 권 없음'으로 답한다
        next_book = BookService.get_next_book(db_type, book_id, user_id=user_id) if visible else None
        return jsonify({'success': True, 'next_book': next_book})
    except Exception as e:
        return error_response(e)

@book_routes_bp.route('/api/media/books/<int:book_id>/info', methods=['GET'])
@login_required
def get_book_info(book_id):
    """단일 도서의 메타정보 조회 (Viewer에서 total_pages=0일 때 동적 계산용)"""
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    
    try:
        if not can_see_book(db_type, book_id, session.get('user_id'), session.get('role')):
            return jsonify({'success': False, 'error': 'Book not found'}), 404
        info = BookInfoService.get_viewer_info(db_type, book_id)
        if info is None:
            return jsonify({'success': False, 'error': 'Book not found'}), 404
        return jsonify({
            'success': True,
            'total_pages': info.get('total_pages', 0),
            'cover_image': info.get('cover_image')
        })
    except Exception as e:
        return error_response(e)

@book_routes_bp.route('/api/media/books/<int:book_id>/reader-info', methods=['GET'])
@login_required
def get_book_reader_info(book_id):
    """book_id만으로 openReader()를 즉시 호출할 수 있도록 제목/포맷/읽기 진척도를 반환 (킷오스크 모드 등 외부 딥링크용)"""
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403

    user_id = session.get('user_id')
    try:
        if not can_see_book(db_type, book_id, session.get('user_id'), session.get('role')):
            return jsonify({'success': False, 'error': 'Book not found'}), 404
        info = BookInfoService.get_reader_info(db_type, book_id, user_id=user_id)
        if info is None:
            return jsonify({'success': False, 'error': 'Book not found'}), 404
        return jsonify({'success': True, 'book': info})
    except Exception as e:
        return error_response(e)

@book_routes_bp.route('/api/media/books/<int:book_id>/favorite', methods=['POST', 'PATCH'])
@login_required
def toggle_book_favorite(book_id):
    """특정 도서의 즐겨찾기 상태 변경"""
    db_type = request.form.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    user_id = current_user_id()
    try:
        is_favorite = int(request.form.get('is_favorite', 0))
    except ValueError:
        is_favorite = 0

    try:
        BookService.update_favorite(db_type, book_id, is_favorite, user_id=user_id)
        from services.series_service import SeriesService
        SeriesService.invalidate_all_books_cache()
        return jsonify({'success': True, 'message': _t('api.msg_favorite_updated')})
    except Exception as e:
        return error_response(e)

@book_routes_bp.route('/api/media/books/<int:book_id>/cover-align', methods=['POST', 'PATCH'])
@login_required
def update_book_cover_align(book_id):
    """도서 1권의 커버 썸네일 정렬(왼쪽/중앙/오른쪽) 변경 — 이중 페이지 스캔본 대응"""
    db_type = request.form.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    align = request.form.get('align', 'center').strip()

    try:
        updated = BookService.update_cover_align(db_type, book_id, align)
        if not updated:
            return jsonify({'success': False, 'error': f'해당 book_id={book_id}를 찾을 수 없습니다 (type={db_type}).'}), 404
        from services.series_service import SeriesService
        SeriesService.invalidate_all_books_cache()
        return jsonify({'success': True})
    except Exception as e:
        return error_response(e)

@book_routes_bp.route('/api/media/series/favorite', methods=['POST', 'PATCH'])
@login_required
def toggle_series_favorite_api():
    """특정 시리즈 전체의 즐겨찾기 상태 변경"""
    db_type = request.form.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    user_id = current_user_id()
    series_name = request.form.get('series_name', '').strip()
    try:
        is_favorite = int(request.form.get('is_favorite', 0))
    except ValueError:
        is_favorite = 0
    # Optional: the card's category. Without it every same-named series in
    # every category is toggled together.
    library_id_raw = request.form.get('library_id', '').strip()
    library_id = int(library_id_raw) if library_id_raw.isdigit() else None

    if not series_name:
        return jsonify({'success': False, 'error': 'series_name이 누락되었습니다.'}), 400

    try:
        BookService.update_series_favorite(db_type, series_name, is_favorite, user_id=user_id, library_id=library_id)
        from services.series_service import SeriesService
        SeriesService.invalidate_all_books_cache()
        return jsonify({'success': True, 'message': _t('api.msg_series_favorite_updated')})
    except Exception as e:
        return error_response(e)

@book_routes_bp.route('/api/media/author/favorite', methods=['POST', 'PATCH'])
@login_required
def toggle_author_favorite_api():
    """작가별 모음 카드 - 해당 작가(정규화 키)의 모든 작품 즐겨찾기 일괄 등록/해제"""
    db_type = request.form.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    user_id = current_user_id()
    author_key = request.form.get('author_key', '').strip()
    try:
        is_favorite = int(request.form.get('is_favorite', 0))
    except ValueError:
        is_favorite = 0

    if not author_key:
        return jsonify({'success': False, 'error': 'author_key가 누락되었습니다.'}), 400

    try:
        BookService.update_author_favorite(db_type, author_key, is_favorite, user_id=user_id)
        from services.series_service import SeriesService
        SeriesService.invalidate_all_books_cache()
        return jsonify({'success': True, 'message': _t('api.msg_series_favorite_updated')})
    except Exception as e:
        return error_response(e)

@book_routes_bp.route('/api/media/books/<int:book_id>/epaper', methods=['GET'])
@login_required
def download_epaper_book(book_id):
    """기기용 받기(컨텍스트 메뉴): 사용자의 "웹 받기 기기"(EPAPER_WEB_DEVICE) 프로필로 변환한 EPUB.
    일반 도서관 EPUB/TXT만. 권한은 다운로드 버튼과 같다(다운로드 권한·책별 등급) + 카테고리 권한.
    503(Retry-After) = 변환 중, 422 = 변환 불가 - 기기 피드(/opds-epaper/v1)와 같은 뜻이다."""
    db_type = 'general'
    if not check_download_permission():
        return jsonify({'success': False, 'error': _t('api.err_no_download_access')}), 403
    if not check_book_rating_permission(db_type, book_id):
        return jsonify({'success': False, 'error': _t('api.err_no_rating_access')}), 403
    from services import epaper_service
    user_id = session.get('user_id')
    profile = epaper_service.profile_for_user(user_id, 'web')
    if profile is None:
        return jsonify({'success': False, 'error': 'epaper_web_device_not_set'}), 409
    from repositories.epaper_feed_repository import EpaperFeedRepository
    book = EpaperFeedRepository.get_book(db_type, book_id, user_id, session.get('role'))
    if not book:
        return jsonify({'success': False, 'error': _t('api.err_book_not_found')}), 404
    from api.opds_epaper import AUTHOR_MAX, TITLE_MAX, _send_cached, clean_name
    from urllib.parse import quote
    try:
        epub_path, meta = epaper_service.get_book_epub(db_type, book, profile=profile)
    except epaper_service.Pending as p:
        res = jsonify({'success': False, 'error': 'converting', 'retry_after': p.retry_after})
        res.status_code = 503
        res.headers['Retry-After'] = str(int(p.retry_after))
        return res
    except epaper_service.ConversionFailed as e:
        return jsonify({'success': False, 'error': 'conversion_failed', 'reason': str(e.reason)[:120]}), 422
    epaper_service.mark_downloaded(epub_path, meta)
    print(f"[EPAPER] web download book={book_id} user={session.get('username') or user_id} profile={meta.get('profile')}")
    name = clean_name(' - '.join(x for x in (clean_name(book.get('author'), AUTHOR_MAX),
                                              clean_name(book.get('title'), TITLE_MAX)) if x), 120) or f'book_{book_id}'
    response = _send_cached(epub_path, f'book_{book_id}.epub',
                            f"attachment; filename=\"book_{book_id}.epub\"; filename*=UTF-8''{quote(name + '.epub', safe='')}",
                            meta)
    # 기기에서 □로 보일 글자 요약 (BookOasis 펌웨어 기기만). 받기 완료 토스트에 붙는다
    glyphs = epaper_service.glyph_summary(meta, profile)
    if glyphs:
        import json
        response.headers['X-Epaper-Glyphs'] = quote(json.dumps(glyphs, ensure_ascii=False, separators=(',', ':')), safe='')
    return response


@book_routes_bp.route('/api/media/books/<int:book_id>/download', methods=['GET'])
@login_required
def download_book(book_id):
    """도서 파일을 다운로드합니다 (EPUB/PDF/TXT 전용 — iOS Books 앱 등 외부 앱 연동용)"""
    db_type = request.args.get('type', 'general')
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    if not check_download_permission():
        return jsonify({'success': False, 'error': _t('api.err_no_download_access')}), 403
    if not check_book_rating_permission(db_type, book_id):
        return jsonify({'success': False, 'error': _t('api.err_no_rating_access')}), 403

    ALLOWED_FORMATS = ('epub', 'pdf', 'txt')

    try:
        # /opds/download와 같은 규칙: 카테고리 권한이 없으면 없는 책과 똑같이 답한다
        if not can_see_book(db_type, book_id, session.get('user_id'), session.get('role')):
            return jsonify({'success': False, 'error': _t('api.err_book_not_found')}), 404
        from repositories.book_repository import BookRepository
        row = BookRepository.get_book_basic_info(db_type, book_id)

        if not row:
            return jsonify({'success': False, 'error': _t('api.err_book_not_found')}), 404

        file_path = row['file_path']
        file_format = (row['file_format'] or '').lower()

        if file_format not in ALLOWED_FORMATS:
            return jsonify({'success': False, 'error': '다운로드는 EPUB, PDF, TXT 포맷만 지원합니다.'}), 400

        if not os.path.exists(file_path):
            return jsonify({'success': False, 'error': _t('api.err_file_not_found')}), 404

        filename = os.path.basename(file_path)
        mime_type, _ = mimetypes.guess_type(file_path)
        if not mime_type:
            mime_map = {'epub': 'application/epub+zip', 'pdf': 'application/pdf', 'txt': 'text/plain'}
            mime_type = mime_map.get(file_format, 'application/octet-stream')

        return send_file(
            file_path,
            as_attachment=True,
            download_name=filename,
            mimetype=mime_type
        )
    except Exception as e:
        import traceback
        print(f"[Download API] Error:\n{traceback.format_exc()}")
        return error_response(e)

@book_routes_bp.route('/api/media/lock-metadata', methods=['POST'])
@admin_required
def lock_media_metadata():
    """도서/시리즈 메타데이터 잠금 (metadata_locked = 1) - 테이블 뷰 자물쇠 토글용 (일반·성인 도서)."""
    db_type = request.form.get('type', 'general')
    if db_type not in ('general', 'adult'):
        return jsonify({'success': False, 'error': 'unsupported type'}), 400
    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403
    try:
        from repositories.book_repository import BookRepository
        success = BookRepository.set_media_metadata_lock(
            db_type, True,
            series_name=request.form.get('series_name'),
            library_id=request.form.get('library_id'),
            book_id=request.form.get('book_id'),
        )
        if success:
            return jsonify({'success': True})
        return jsonify({'success': False, 'error': '해당 도서/시리즈를 찾을 수 없습니다.'}), 404
    except Exception as e:
        return error_response(e)

@book_routes_bp.route('/api/media/unlock-metadata', methods=['POST'])
@admin_required
def unlock_media_metadata():
    """도서 및 시리즈 메타데이터 잠금 해제 (metadata_locked = 0)"""
    db_type = request.form.get('type', 'general')
    series_name = request.form.get('series_name')
    library_id = request.form.get('library_id')
    book_id = request.form.get('book_id')

    if not check_adult_permission(db_type):
        return jsonify({'success': False, 'error': _t('api.err_no_adult_access')}), 403

    try:
        if db_type == 'audiobook':
            from repositories.audiobook_repository import AudiobookRepository
            success = bool(book_id) and str(book_id).isdigit() and AudiobookRepository.unlock_metadata(int(book_id))
            if success:
                return jsonify({'success': True, 'message': '메타데이터 잠금이 해제되었습니다.'})
            return jsonify({'success': False, 'error': '해당 오디오북을 찾을 수 없거나 이미 해제되었습니다.'}), 404
        from repositories.book_repository import BookRepository
        success = BookRepository.unlock_media_metadata(
            db_type=db_type,
            series_name=series_name,
            library_id=library_id,
            book_id=book_id
        )
        if success:
            try:
                from utils.redis_helper import redis_delete_pattern
                redis_delete_pattern(f"cache:history*:{db_type}:*")
                redis_delete_pattern(f"cache:recent_added*:{db_type}:*")
            except Exception:
                pass
            return jsonify({'success': True, 'message': '메타데이터 잠금이 해제되었습니다.'})
        else:
            return jsonify({'success': False, 'error': '해당 도서/시리즈를 찾을 수 없거나 이미 해제되었습니다.'}), 404
    except Exception as e:
        return error_response(e)
