# -*- coding: utf-8 -*-
import os
# pyrefly: ignore [missing-import]
from repositories.audiobook_repository import AudiobookRepository
from repositories.video_repository import VideoRepository
from repositories.book_repository import BookRepository
from utils.sort_helper import natural_sort_key
from utils.cover_helper import get_cover_image_with_t, resolve_series_cover, invalidate_series_cover_cache
from utils.redis_helper import redis_delete_pattern
from utils.permission_clause import build_library_permission_clause
from services.cover_storage_service import get_covers_dir
from services.playback_progress import overall_progress_pct
from services.reading_progress_service import get_book_complete_percent

# album.yaml genres의 분류 머리말처럼 정보가 없는 값
_MUSIC_GENRE_NOISE = {'전체', 'all'}


def _music_year_and_genres(audiobook_row, lookup):
    """음악 앨범 상세 머리 정보 줄용 (발매 연도, 장르 문자열). album.yaml(발매일·장르) → 외부 조회 결과 순."""
    year = str(audiobook_row.get('premiered') or '')[:4]
    genres = []
    folder = audiobook_row.get('folder_path')
    if folder:
        from services.music_lyrics_service import load_album_yaml
        raw = (load_album_yaml(folder) or {}).get('genres')
        if isinstance(raw, list):
            genres = [str(g).strip() for g in raw if str(g).strip() and str(g).strip().lower() not in _MUSIC_GENRE_NOISE]
    if lookup:
        year = year or str(lookup.get('year') or '')[:4]
        if not genres and lookup.get('genres'):
            genres = [g.strip() for g in str(lookup['genres']).split(',') if g.strip()]
    return (year if year.isdigit() else ''), ', '.join(genres)

class BookDetailService:
    @staticmethod
    def get_media_detail(db_type, series_name, library_id='all', user_id=1, role=None, restrict_same_directory=True, representative_book_id=None):
        if db_type == 'audiobook':
            audiobook_row = None
            if representative_book_id:
                try:
                    audiobook_row = AudiobookRepository.get_audiobook_by_id(int(representative_book_id))
                except Exception:
                    pass
            
            if not audiobook_row and series_name:
                audiobook_row = AudiobookRepository.get_audiobook_by_series_or_folder_name(series_name)

            if not audiobook_row:
                audiobook_row = AudiobookRepository.get_first_audiobook()

            if not audiobook_row:
                return {'series_name': series_name, 'author': '-', 'publisher': '-', 'summary': '등록된 오디오북이 없습니다.', 'cover_image': ''}, []

            aid = audiobook_row['id']
            from services.category_service import CategoryService
            is_music = CategoryService.is_music_library(audiobook_row.get('library_id'))

            # 사용자 진행도
            prog_row = AudiobookRepository.get_audiobook_progress(aid, user_id)
            current_track_id = prog_row['current_track_id'] if prog_row else None
            current_time = prog_row['current_time'] if prog_row else 0.0
            total_progress_pct = prog_row['total_progress_pct'] if (prog_row and 'total_progress_pct' in prog_row) else 0.0
            is_completed = prog_row['is_completed'] if (prog_row and 'is_completed' in prog_row) else 0

            # 트랙 목록
            track_rows = AudiobookRepository.get_audiobook_tracks(aid)
            # 예전에 저장된 값은 앞 트랙의 길이가 빠져 있어, 저장값 대신 지금 위치로 다시 계산한다
            if prog_row:
                recalculated = overall_progress_pct(track_rows, current_track_id, current_time, is_completed)
                if recalculated is not None:
                    total_progress_pct = recalculated
            track_progress = AudiobookRepository.get_audiobook_track_progress(aid, user_id)
            current_track_number = None
            if current_track_id is not None:
                current_track = next((row for row in track_rows if int(row['id']) == int(current_track_id)), None)
                if current_track:
                    current_track_number = int(current_track.get('track_number') or 0)

            meta = {
                'id': aid,
                'series_name': audiobook_row['title'],
                'series_alias': '',
                'author': audiobook_row['author'] or '-',
                'isbn': '',
                'web_id': audiobook_row['web_id'] or '',
                'publisher': audiobook_row['publisher'] or '-',
                'code': audiobook_row['code'] or '',
                'ratings': audiobook_row['ratings'] or 0.0,
                'summary': audiobook_row['description'] or audiobook_row['author_intro'] or '등록된 설명이 없습니다.',
                # 목록/대시보드와 같이 updated_at으로 주소를 바꿔, 표지를 바꾼 뒤 브라우저 캐시(1일)가 옛 표지를 보여 주지 않게 한다
                'cover_image': get_cover_image_with_t(f"/api/media/audiobooks/{aid}/cover", audiobook_row.get('updated_at')),
                'total_duration': audiobook_row['total_duration'] or 0.0,
                'total_tracks': audiobook_row['total_tracks'] or len(track_rows),
                'file_type': audiobook_row['file_type'] or 'multi',
                'is_favorite': audiobook_row['is_favorite'] or 0,
                'current_track_id': current_track_id,
                'current_time': current_time,
                'total_progress_pct': total_progress_pct,
                'is_completed': is_completed,
                'is_music': is_music,
                'metadata_locked': int(audiobook_row.get('metadata_locked') or 0)
            }
            if is_music:
                # album.yaml이 없던 앨범: 외부 조회 결과(플러그인 폴백)를 빈 칸에만 채운다
                from services.music_lookup_service import get_found_lookup
                lookup = get_found_lookup(aid)
                if lookup:
                    if meta['author'] in ('', '-') and lookup.get('artist'):
                        meta['author'] = lookup['artist']
                    if not (audiobook_row['description'] or audiobook_row['author_intro']) and lookup.get('summary'):
                        meta['summary'] = lookup['summary']
                    meta['music_lookup'] = {k: lookup.get(k) for k in ('source', 'year', 'genres', 'source_url')}
                # 상세 머리 정보 줄용: 발매 연도·장르 (album.yaml → 외부 조회 결과)
                meta['music_year'], meta['music_genres'] = _music_year_and_genres(audiobook_row, lookup)

            complete_pct = get_book_complete_percent(user_id)
            books_list = []
            for t in track_rows:
                dur_sec = t['duration'] or 0.0
                mins = int(dur_sec // 60)
                secs = int(dur_sec % 60)
                # 원격 카테고리는 재생하기 전엔 길이를 모른다(스캔이 파일을 열지 않음) - 00:00 대신 '-'
                time_str = '-' if dur_sec <= 0 else f"{mins:02d}:{secs:02d}"
                saved_track_progress = track_progress.get(int(t['id']))
                if is_completed:
                    track_progress_pct = 100.0
                    is_track_completed = 1
                elif saved_track_progress:
                    track_progress_pct = float(saved_track_progress.get('progress_pct') or 0.0)
                    is_track_completed = 1 if track_progress_pct >= complete_pct else 0
                elif current_track_number is not None and int(t.get('track_number') or 0) < current_track_number:
                    track_progress_pct = 100.0
                    is_track_completed = 1
                elif current_track_id is not None and int(t['id']) == int(current_track_id) and float(dur_sec or 0.0) > 0:
                    track_progress_pct = min(100.0, (float(current_time or 0.0) / float(dur_sec)) * 100.0)
                    is_track_completed = 1 if track_progress_pct >= complete_pct else 0
                else:
                    track_progress_pct = 0.0
                    is_track_completed = 0

                books_list.append({
                    'id': t['id'],
                    'audiobook_id': aid,
                    'track_number': t['track_number'],
                    'track_code': t['track_code'] or str(t['track_number']),
                    # 음악 카테고리는 태그(없으면 파일명에서 만든) 곡 제목/아티스트를 보여준다
                    'title': (t.get('title') if is_music else None) or t['filename'],
                    'artist': t.get('artist') if is_music else None,
                    'file_format': t['format'] or 'mp3',
                    'duration': dur_sec,
                    'time_str': time_str,
                    'track_progress_pct': track_progress_pct,
                    'is_track_completed': is_track_completed,
                    'file_size': t['file_size'] or 0,
                    'file_path': t['file_path'],
                    'total_pages': mins if mins > 0 else 1,
                    # 음악: 곡마다 원래 앨범이 다를 수 있어(차트 모음) 곡 파일의 내장 아트를 쓴다
                    'cover_image': f"/api/media/audiobooks/{aid}/tracks/{t['id']}/cover" if is_music else meta['cover_image'],
                    'is_completed': 1 if prog_row and prog_row['is_completed'] else 0,
                    'is_favorite': meta['is_favorite'],
                })

            return meta, books_list

        if db_type == 'video':
            video_row = None
            if representative_book_id:
                try:
                    video_row = VideoRepository.get_video_by_id(int(representative_book_id))
                except Exception:
                    pass

            if not video_row and series_name:
                video_row = VideoRepository.get_video_by_title_or_folder_name(series_name)

            if not video_row:
                return {'series_name': series_name, 'author': '-', 'publisher': '-', 'summary': '등록된 영상 강좌가 없습니다.', 'cover_image': ''}, []

            vid = video_row['id']

            # 사용자 진행도
            prog_row = VideoRepository.get_video_progress(vid, user_id)
            current_episode_id = prog_row['current_episode_id'] if prog_row else None
            current_time = prog_row['current_time'] if prog_row else 0.0
            total_progress_pct = prog_row['total_progress_pct'] if (prog_row and 'total_progress_pct' in prog_row) else 0.0
            is_completed = prog_row['is_completed'] if (prog_row and 'is_completed' in prog_row) else 0

            # 에피소드 목록
            episode_rows = VideoRepository.get_video_episodes(vid)
            # 예전에 저장된 값은 앞 에피소드의 길이가 빠져 있어, 저장값 대신 지금 위치로 다시 계산한다
            if prog_row:
                recalculated = overall_progress_pct(episode_rows, current_episode_id, current_time, is_completed)
                if recalculated is not None:
                    total_progress_pct = recalculated
            episode_progress = VideoRepository.get_video_episode_progress_map(vid, user_id)

            meta = {
                'id': vid,
                'series_name': video_row['title'],
                'series_alias': '',
                'author': '-',
                'isbn': '',
                'web_id': video_row['web_id'] or '',
                'publisher': '-',
                'code': video_row['web_id'] or '',
                'ratings': 0.0,
                'summary': video_row['description'] or '등록된 설명이 없습니다.',
                'genre': video_row['genres'] or '',
                'tags': '',
                'cover_image': get_cover_image_with_t(f"/api/media/videos/{vid}/cover", video_row.get('updated_at')),
                'total_duration': video_row['total_duration'] or 0.0,
                'total_episodes': video_row['total_episodes'] or len(episode_rows),
                'is_favorite': video_row['is_favorite'] or 0,
                'current_episode_id': current_episode_id,
                'current_time': current_time,
                'total_progress_pct': total_progress_pct,
                'is_completed': is_completed,
                'metadata_locked': 0
            }

            complete_pct = get_book_complete_percent(user_id)
            books_list = []
            for ep in episode_rows:
                dur_sec = ep['duration'] or 0.0
                mins = int(dur_sec // 60)
                secs = int(dur_sec % 60)
                time_str = f"{mins:02d}:{secs:02d}"
                saved_ep_progress = episode_progress.get(int(ep['id']))
                if is_completed:
                    ep_progress_pct = 100.0
                    is_ep_completed = 1
                elif saved_ep_progress:
                    ep_progress_pct = float(saved_ep_progress.get('progress_pct') or 0.0)
                    is_ep_completed = 1 if ep_progress_pct >= complete_pct else 0
                elif current_episode_id is not None and int(ep['id']) == int(current_episode_id) and float(dur_sec or 0.0) > 0:
                    ep_progress_pct = min(100.0, (float(current_time or 0.0) / float(dur_sec)) * 100.0)
                    is_ep_completed = 1 if ep_progress_pct >= complete_pct else 0
                else:
                    ep_progress_pct = 0.0
                    is_ep_completed = 0

                books_list.append({
                    'id': ep['id'],
                    'video_id': vid,
                    'episode_number': ep['episode_number'],
                    'episode_code': ep['episode_code'] or '',
                    'title': ep['title'] or ep['filename'],
                    'file_format': ep['format'] or 'mp4',
                    'duration': dur_sec,
                    'time_str': time_str,
                    'premiered': ep['premiered'] or '',
                    'episode_progress_pct': ep_progress_pct,
                    'is_episode_completed': is_ep_completed,
                    'file_size': ep['file_size'] or 0,
                    'file_path': ep['file_path'],
                    'cover_image': meta['cover_image'],
                    'is_completed': 1 if prog_row and prog_row['is_completed'] else 0,
                    'is_favorite': meta['is_favorite'],
                    'has_subtitle': 1 if ep['subtitle_path'] else 0,
                })

            return meta, books_list

        # 권한 제어 절 정보 결정
        perm_clause, perm_params = build_library_permission_clause(user_id, role, alias='books')
        perm_clause_b, _ = build_library_permission_clause(user_id, role, alias='b')

        def _comparison_dir(path, file_format):
            normalized = (path or '').replace('\\', '/')
            if not normalized:
                return ''
            if str(file_format or '').lower() == 'imgdir' and normalized.endswith('/__folder__.imgdir'):
                return os.path.dirname(os.path.dirname(path))
            return os.path.dirname(path)

        anchor_dir = None

        if representative_book_id:
            try:
                rep_id_int = int(representative_book_id)
                rep_row = BookRepository.get_representative_book_info(db_type, rep_id_int, perm_clause, perm_params)
                if rep_row:
                    series_name = rep_row['series_name'] or series_name
                    library_id = rep_row['library_id'] if rep_row['library_id'] is not None else library_id
                    anchor_dir = _comparison_dir(rep_row['file_path'], rep_row['file_format'])
            except (ValueError, TypeError):
                pass

        if series_name:
            series_name = BookRepository.resolve_series_name_by_alias(db_type, series_name, perm_clause, perm_params)

        if not library_id or library_id in ('all', 'history', 'favorite', 'home'):
            resolved_lib_id = BookRepository.resolve_series_library_id(db_type, series_name, perm_clause, perm_params)
            if resolved_lib_id:
                library_id = resolved_lib_id

        use_lib_filter = library_id and library_id not in ('all', 'history', 'favorite', 'home')

        # 1. 시리즈 메타 정보 조회
        meta_row = BookRepository.get_series_meta(db_type, series_name, library_id, perm_clause, perm_params)

        # 2. 책 목록 조회
        books_rows = BookRepository.get_books_by_series_detail(db_type, series_name, library_id, user_id, perm_clause_b, perm_params)

        # 실제 covers 폴더 내 시리즈 이미지 갱신 타임스탬프 쿼리
        latest_updated = BookRepository.get_series_latest_updated(db_type, series_name, perm_clause, perm_params)

        covers_dir = get_covers_dir()

        # library_id 정보 결정
        lib_id = None
        if use_lib_filter:
            lib_id = library_id
        elif books_rows:
            for b in books_rows:
                if b['library_id']:
                    lib_id = b['library_id']
                    break

        # 대표 커버 이미지 매핑 및 실존 여부 확인 (Fallback 적용)
        final_cover = resolve_series_cover(
            series_name=series_name,
            lib_id=lib_id,
            db_cover=books_rows[0]['cover_image'] if books_rows else None,
            covers_dir=covers_dir,
            conn=None,
            candidates_rows=books_rows
        )

        # 배너는 표지처럼 대체 후보를 뒤지지 않는다(공유 드라이브 도서관리 담당자 합의 범위 -
        # 필수 아님) - 시리즈 내 아무 권이나 배너가 있으면 그걸 대표 배너로 사용
        banner_row = next((b for b in books_rows if b.get('banner_image')), None)
        final_banner = banner_row['banner_image'] if banner_row else None
        banner_updated = banner_row['banner_updated_at'] if banner_row else None

        def _val(row, key, default=''):
            return row[key] if row and row[key] else default

        meta = {
            'series_name': series_name,
            'series_alias': _val(meta_row, 'series_alias', ''),
            'author'   : _val(meta_row, 'author',    '-'),
            'isbn'     : _val(meta_row, 'isbn',      ''),
            'web_id'   : '',
            'publisher': _val(meta_row, 'publisher', '-'),
            'link'     : _val(meta_row, 'link',       ''),
            'score'    : _val(meta_row, 'score',       0),
            'summary'  : _val(meta_row, 'summary', '등록된 설명이 없습니다.'),
            'genre'    : _val(meta_row, 'genre',      ''),
            'tags'     : _val(meta_row, 'tags',       ''),
            'books_lv' : _val(meta_row, 'books_lv',   ''),
            'publication_status': _val(meta_row, 'publication_status', ''),
            'cover_artist': _val(meta_row, 'cover_artist', ''),
            'teams'    : _val(meta_row, 'teams',      ''),
            'locations': _val(meta_row, 'locations',  ''),
            'characters': _val(meta_row, 'characters', ''),
            'metadata_locked': meta_row.get('metadata_locked', 0) if meta_row else (1 if any(b.get('metadata_locked', 0) == 1 for b in books_rows) else 0),
            'cover_image': get_cover_image_with_t(final_cover, latest_updated),
            'banner_image': get_cover_image_with_t(final_banner, banner_updated) if final_banner else ''
        }

        # 그리드 카드 대신 상세화면 헤더에서만 "메타데이터 미연결"을 표시하기로 했으므로
        # (그리드에서는 카드 개수가 많아 시각적 잡음이 컸음), 시리즈 목록 조회의
        # book_metadata_exists_sql()과 동일한 판정 기준(제목/경로/커버/잠금 필드 제외)을
        # 여기서도 그대로 따른다 - 이미 로드된 meta_row 하나만 보면 된다(대표 메타 행이
        # summary 채워진 쪽을 우선 선택하므로, 그 행에 값이 하나도 없으면 시리즈 전체에
        # 실제 메타데이터가 없다고 봐도 무방하다).
        _metadata_fields = (
            'author', 'isbn', 'publisher', 'link', 'summary', 'genre', 'tags',
            'books_lv', 'publication_status', 'cover_artist', 'teams', 'locations',
            'characters', 'series_alias',
        )
        meta['has_metadata'] = 1 if meta_row and (
            any(str(meta_row.get(field) or '').strip() not in ('', '등록된 설명이 없습니다.') for field in _metadata_fields)
            or float(meta_row.get('score') or 0) != 0
        ) else 0

        from services.content_rating_service import ContentRatingService
        effective_level = ContentRatingService.compute_effective_level(meta['books_lv'], meta['genre'], meta['tags'])
        meta['content_rating_level'] = effective_level
        meta['content_rating_label'] = ContentRatingService.get_level_label(effective_level)

        # publication_status(연재상태)는 원본 코드(0/1/2)로 저장되며(tools/scanner/metadata/kavita_yaml.py
        # 참고), 값이 없거나 인식되지 않는 코드(3 이상 등 향후 소스 추가분)는 "알 수 없음"으로 표시한다.
        meta['publication_status_label'] = {'0': '연재', '1': '휴재', '2': '완결'}.get(meta['publication_status'], '알 수 없음')

        books_list = []
        for b in books_rows:
            clean_title = b['title']
            file_format = (b['file_format'] or '').lower()
            if file_format == 'imgdir' and b['file_path']:
                clean_title = os.path.basename(os.path.dirname(b['file_path'])) or clean_title
            elif b['file_path']:
                filename_with_ext = os.path.basename(b['file_path'])
                clean_title, _ = os.path.splitext(filename_with_ext)
                
            total_pages = b['total_pages'] or 0
            has_offsets_val = b.get('has_offsets', 0)
            if total_pages > 0 or (b.get('file_format') or '').lower() not in ('zip', 'cbz'):
                has_offsets_val = 1

            books_list.append({
                'id'          : b['id'],
                'title'       : clean_title,
                'title_alias' : b.get('title_alias', '') or '',
                'file_format' : b['file_format'],
                'total_pages' : total_pages,
                'has_offsets' : has_offsets_val,
                'cover_image' : get_cover_image_with_t(b['cover_image'], b['cover_updated_at']),
                'file_path'   : b['file_path'] or '',
                'pages_read'  : b['pages_read']  or 0,
                'is_completed': b['is_completed'] or 0,
                'is_favorite' : b['is_favorite'] or 0,
                'last_read_at': b['last_read_at'] or '',
                'metadata_locked': b.get('metadata_locked', 0),
                'cover_align': b.get('cover_align') or 'center',
            })
        
        # 부모 디렉토리 기반 단행본 격리 필터
        if restrict_same_directory and books_list:
            target_dir = anchor_dir
            if not target_dir:
                target_dir = _comparison_dir(books_list[0]['file_path'], books_list[0]['file_format'])
            if target_dir:
                books_list = [
                    bk for bk in books_list
                    if bk['file_path'] and _comparison_dir(bk['file_path'], bk['file_format']) == target_dir
                ]
                
        books_list.sort(key=lambda x: natural_sort_key(x['title']))
        return meta, books_list

    @staticmethod
    def update_media_detail(db_type, series_name, author, isbn, publisher, summary, link, genre='', tags='', cover_file=None, series_alias=None, books_lv=None, publication_status=None, audiobook_id=None, library_id=None):
        import hashlib

        if db_type == 'audiobook':
            dest_path = None
            try:
                previous_poster = None
                if audiobook_id:
                    previous_poster = (AudiobookRepository.get_audiobook_by_id(int(audiobook_id)) or {}).get('poster')
                if cover_file:
                    # poster는 커버 캐시(/api/media/audiobooks/<id>/cover)가 읽는 로컬 경로여야 한다.
                    # 캐시·ETag가 경로 기준이라 올릴 때마다 내용 해시로 새 파일명을 쓴다.
                    data = cover_file.read()
                    target_covers_dir = os.path.join(get_covers_dir(), 'audiobook')
                    os.makedirs(target_covers_dir, exist_ok=True)
                    owner = f"id{int(audiobook_id)}" if audiobook_id else hashlib.md5(series_name.encode('utf-8')).hexdigest()[:12]
                    dest_path = os.path.join(target_covers_dir, f"audiobook_{owner}_{hashlib.sha1(data).hexdigest()[:12]}.jpg")
                    with open(dest_path, 'wb') as f:
                        f.write(data)

                AudiobookRepository.update_media_detail(series_name, author, isbn, publisher, summary,
                                                        poster=dest_path, audiobook_id=audiobook_id)
                # 예전에 올린 수동 표지 파일 정리 (폴더 이미지 등 라이브러리 쪽 파일은 건드리지 않는다)
                if dest_path and previous_poster and os.path.normpath(previous_poster) != os.path.normpath(dest_path) \
                        and os.path.dirname(os.path.normpath(previous_poster)) == os.path.normpath(target_covers_dir):
                    try:
                        os.remove(previous_poster)
                    except OSError:
                        pass

                # In-Memory 및 Redis 캐시 파기
                invalidate_series_cover_cache(db_type='audiobook', lib_id=None, series_name=series_name)
                try:
                    redis_delete_pattern("cache:history*:audiobook:*")
                    redis_delete_pattern("cache:recent_added*:audiobook:*")
                except Exception as cache_err:
                    print(f"[BookDetailService WARNING] Failed to clear audiobook Redis cache: {cache_err}")

                return True, f'"{series_name}" 메타정보가 성공적으로 수정되었습니다.'
            except Exception as e:
                print(f"[BookDetailService] Error updating audiobook metadata: {e}")
                if dest_path:  # DB에 반영되지 않은 표지 파일을 남기지 않는다
                    try:
                        os.remove(dest_path)
                    except OSError:
                        pass
                return False, f'DB 업데이트 오류: {str(e)}'
        
        # 1. 해당 시리즈에 속한 도서의 library_id와 대표 book 레코드 1개 조회
        from repositories.book_repository import BookRepository
        # 카테고리가 정해지지 않았으면 이 이름이 있는 카테고리를 찾는다. 같은 이름이 여러 카테고리에 있으면
        # 어느 쪽인지 알 수 없으므로 고치지 않는다 (예전엔 시리즈명만으로 전부 바꿔 다른 카테고리까지 바뀌었다)
        if library_id is not None and str(library_id).strip().isdigit():
            library_id = int(str(library_id).strip())
        else:
            found = BookRepository.list_series_library_ids(db_type, series_name, limit=2)
            if not found:
                return False, '해당 시리즈에 속한 도서를 찾을 수 없습니다.'
            if len(found) > 1:
                return False, f'"{series_name}" 시리즈가 여러 카테고리에 있습니다. 카테고리(library_id)를 지정해 주세요.'
            library_id = found[0]
        
        try:
            cover_image_url = None
            # 2. 커버 이미지 파일 업로드 처리
            if cover_file:
                covers_dir = get_covers_dir()
                
                target_covers_dir = os.path.join(covers_dir, str(library_id))
                os.makedirs(target_covers_dir, exist_ok=True)
                
                series_hash = hashlib.md5(series_name.encode('utf-8')).hexdigest()
                cover_filename = f"series_{series_hash}.jpg"
                dest_path = os.path.join(target_covers_dir, cover_filename)
                
                cover_file.save(dest_path)
                cover_image_url = f"/api/media/covers/{library_id}/{cover_filename}"
                print(f"[BookDetailService] Series cover uploaded manually: {dest_path} -> {cover_image_url}")
            
            # 3. 시리즈 메타 정보 일괄 업데이트
            BookRepository.update_media_detail(db_type, series_name, author, isbn, publisher, summary, link, genre, tags, series_alias=series_alias, cover_image_url=cover_image_url, books_lv=books_lv, publication_status=publication_status, library_id=library_id)
            
            # 4. In-Memory 표지 캐시 및 Redis 캐시 무효화
            invalidate_series_cover_cache(db_type=db_type, lib_id=library_id, series_name=series_name)
            invalidate_series_cover_cache(db_type=db_type)
            try:
                redis_delete_pattern(f"cache:history*:{db_type}:*")
                redis_delete_pattern(f"cache:recent_added*:{db_type}:*")
            except Exception as cache_err:
                print(f"[BookDetailService WARNING] Failed to clear Redis cache: {cache_err}")

            return True, f'"{series_name}" 메타정보가 성공적으로 수정되었습니다.'
        except Exception as e:
            print(f"[BookDetailService] Error updating metadata: {e}")
            return False, f'DB 업데이트 오류: {str(e)}'
