# -*- coding: utf-8 -*-
from flask import Blueprint, jsonify, request, session
from api.helpers.route_helpers import error_response, current_user_id
import datetime
from collections import Counter
from utils.i18n import _t
from services.reading_history_service import ReadingHistoryService
from repositories.settings_repository import SettingsRepository
from repositories.reading_progress_repository import ReadingProgressRepository
from services.playback_progress import overall_progress_pct

dashboard_insights_bp = Blueprint('dashboard_insights_api', __name__)


def _progress_pct(book):
    """읽는 중인 책의 진행률. EPUB의 pages_read는 이미 퍼센트라 total_pages로 나누지 않는다(표지 진행 막대 ui.js와 같은 규칙)."""
    pages_read = book.get('pages_read') or 0
    total_pages = book.get('total_pages') or 0
    if str(book.get('file_format') or '').lower() == 'epub':
        return int(min(99, round(pages_read)))
    return int(min(99, round((pages_read / total_pages) * 100))) if total_pages > 0 else 10


def _playback_pct(db_type, item_id, user_id):
    """오디오북·영상 진행률. 이력의 pages_read는 현재 트랙 안의 초라서 트랙 목록을 보고 계산한다."""
    if db_type == 'audiobook':
        from repositories.audiobook_repository import AudiobookRepository
        progress = AudiobookRepository.get_audiobook_progress(item_id, user_id) or {}
        items, current_id = AudiobookRepository.get_audiobook_tracks(item_id), progress.get('current_track_id')
    else:
        from repositories.video_repository import VideoRepository
        progress = VideoRepository.get_video_progress(item_id, user_id) or {}
        items, current_id = VideoRepository.get_video_episodes(item_id), progress.get('current_episode_id')
    return int(round(overall_progress_pct(items, current_id, progress.get('current_time')) or 0))


def _format_label(file_format):
    """파일 형식의 표시 이름. 요청 언어(bookoasis_lang 쿠키)를 따른다."""
    fmt = str(file_format or '').strip().upper()
    if not fmt:
        return _t('dashboard.genre_misc')
    if fmt in ('CBZ', 'CBR', 'ZIP', 'RAR'):
        return _t('dashboard.genre_comic', fmt=fmt)
    if fmt == 'EPUB':
        return _t('dashboard.genre_epub')
    if fmt == 'TXT':
        return _t('dashboard.genre_txt')
    if fmt == 'PDF':
        return _t('dashboard.genre_pdf')
    if fmt in ('MP3', 'M4B'):
        return _t('dashboard.genre_audiobook', fmt=fmt)
    if fmt == 'VIDEO':
        return _t('dashboard.genre_video')
    return _t('dashboard.genre_other_format', fmt=fmt)


def _count_genres(books):
    """장르별 권수. 장르는 쉼표로 나눈다(LibraryService.get_media_genres와 같은 규칙).
    장르가 있는 책이 하나도 없을 때만 파일 형식으로 대신 센다 - 장르와 형식을 섞으면 비율이 뜻을 잃는다."""
    counts = Counter()
    for book in books:
        counts.update({g.strip() for g in str(book.get('genre') or '').split(',') if g.strip()})
    if not counts:
        counts.update(_format_label(book.get('file_format')) for book in books)
    return counts


@dashboard_insights_bp.route('/api/dashboard/insights', methods=['GET'])
def get_dashboard_insights():
    try:
        user_id = current_user_id()

        db_type = request.args.get('library_type', 'general')
        if db_type not in ('general', 'adult', 'audiobook', 'video'):
            db_type = 'general'

        if db_type == 'adult':
            from api.auth import check_adult_permission
            if not check_adult_permission('adult'):
                return jsonify({'success': False, 'error': '성인 카테고리 접근 권한이 없습니다.'}), 403

        # 1. Currently Reading & 히스토리 도서 목록 (검증된 ReadingHistoryService 활용)
        currently_reading = []
        history_books = []
        try:
            history_books = ReadingHistoryService.get_history(db_type, user_id=user_id) or []
            for b in history_books:
                is_comp = b.get('is_completed', 0) == 1
                pages_read = b.get('pages_read', 0)
                if not is_comp and pages_read > 0:
                    pct = _playback_pct(db_type, b['id'], user_id) if db_type in ('audiobook', 'video') else _progress_pct(b)
                    item_dict = dict(b)
                    item_dict['progress_pct'] = max(1, min(98, pct))
                    item_dict['format'] = item_dict.get('file_format', '')
                    item_dict['cover_url'] = b.get('cover_image') or f'/api/cover/{b["id"]}?type={db_type}'
                    currently_reading.append(item_dict)
                    if len(currently_reading) >= 2:
                        break
        except Exception as e:
            print(f"[Insights] Reading history error: {e}")

        # DB settings 테이블에서 저장된 연간 목표 권수 읽기
        target_annual_books = 30
        try:
            val = SettingsRepository.get_value('ANNUAL_READING_GOAL')
            if val and str(val).isdigit():
                target_annual_books = max(1, int(val))
        except Exception as e:
            print(f"[Insights] Read ANNUAL_READING_GOAL error: {e}")

        # 2. Reading Streak & Last 7 Days
        streak_days = 0
        last_7_days = [False] * 7
        today = datetime.date.today()
        
        try:
            read_dates_set = set(ReadingProgressRepository.get_distinct_read_dates(db_type, user_id))

            for i in range(7):
                day_target = today - datetime.timedelta(days=(6 - i))
                if day_target.strftime('%Y-%m-%d') in read_dates_set:
                    last_7_days[i] = True

            check_date = today
            if check_date.strftime('%Y-%m-%d') not in read_dates_set:
                check_date = today - datetime.timedelta(days=1)

            while check_date.strftime('%Y-%m-%d') in read_dates_set:
                streak_days += 1
                check_date -= datetime.timedelta(days=1)

            if streak_days == 0 and len(read_dates_set) > 0:
                streak_days = 1

        except Exception as e:
            print(f"[Insights] Streak query error: {e}")

        # 3. Annual Goal (2026 연간 완독 목표)
        completed_this_year = 0
        current_year = today.year
        try:
            completed_this_year = ReadingProgressRepository.get_completed_count_by_year(db_type, user_id, str(current_year))
        except Exception as e:
            print(f"[Insights] Annual goal error: {e}")

        annual_pct = min(100, int((completed_this_year / target_annual_books) * 100))

        # 4. Monthly Challenge
        completed_this_month = 0
        current_month_str = today.strftime('%Y-%m')
        try:
            completed_this_month = ReadingProgressRepository.get_completed_count_by_month(db_type, user_id, current_month_str)
        except Exception as e:
            print(f"[Insights] Monthly challenge error: {e}")

        target_monthly_books = 5
        monthly_pct = min(100, int((completed_this_month / target_monthly_books) * 100))

        # 5. Genre Breakdown 2026 (읽은 도서 장르/포맷 집계)
        genre_breakdown = []
        try:
            counts = _count_genres(history_books)
            total_genre_cnt = sum(counts.values())
            colors = ['#a855f7', '#38bdf8', '#34d399', '#f97316', '#ec4899']

            for idx, (g_name, g_cnt) in enumerate(counts.most_common(4)):
                g_pct = int(round((g_cnt / total_genre_cnt) * 100)) if total_genre_cnt > 0 else 0
                genre_breakdown.append({
                    'name': g_name,
                    'count': g_cnt,
                    'pct': g_pct,
                    'color': colors[idx % len(colors)]
                })
        except Exception as e:
            print(f"[Insights] Genre breakdown error: {e}")

        return jsonify({
            'success': True,
            'streak': {
                'days': streak_days,
                'last_7_days': last_7_days
            },
            'currently_reading': currently_reading,
            'annual_goal': {
                'year': current_year,
                'target': target_annual_books,
                'completed': completed_this_year,
                'pct': annual_pct
            },
            'monthly_challenge': {
                'month_name': today.strftime('%B'),
                'target': target_monthly_books,
                'completed': completed_this_month,
                'pct': monthly_pct
            },
            'genre_breakdown': genre_breakdown
        })
    except Exception as e:
        return error_response(e)


@dashboard_insights_bp.route('/api/dashboard/goal', methods=['POST'])
def save_reading_goal():
    """연간 독서 목표 권수 저장 API"""
    try:
        data = request.get_json() or {}
        target_books = data.get('target_books')
        if not target_books or not str(target_books).isdigit():
            return jsonify({'success': False, 'error': '유효한 목표 권수를 입력해주세요.'}), 400

        target_val = max(1, int(target_books))

        try:
            SettingsRepository.set_value('ANNUAL_READING_GOAL', str(target_val))
        except Exception as e:
            print(f"[Goal API Save Error] {e}")

        return jsonify({'success': True, 'target_books': target_val})
    except Exception as e:
        return error_response(e)
