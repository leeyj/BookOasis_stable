# -*- coding: utf-8 -*-
# BookOasis Engine (boe-core-a17f3c9) - 라이브러리 스캐너 핵심 로직
# Copyright (c) BookOasis contributors. Licensed under the GNU AGPLv3 (see LICENSE).
# 이 파일을 포함한 수정본을 네트워크 서비스로 운용하는 경우, AGPLv3 13조에 따라
# 이용자에게 대응 소스코드(Corresponding Source)를 제공해야 하며, 5조에 따라
# 위 저작권/라이선스 고지를 임의로 제거할 수 없습니다.
import os
import sys
import gc
import time
import sqlite3
import threading
from concurrent.futures import ThreadPoolExecutor, as_completed

MEDIA_SERVER_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if MEDIA_SERVER_DIR not in sys.path:
    sys.path.append(MEDIA_SERVER_DIR)

import database
from tools.scanner.vfs import trigger_vfs_refresh
from services.webhook_dispatcher import dispatch_webhook_event
from services.webhook_dispatcher import build_book_event_payload, dispatch_standard_book_event
from services.metadata_factory import MetadataFactory
from utils.drive_helper import is_remote_path
from tools.scanner.memory_helper import check_memory_exceeded
from tools.scanner.path_utils import canonical_path, join_canonical, library_scan_roots, path_under_roots
from tools.scanner.db_writer import update_book_metadata, insert_new_book_v2, save_book_offsets, bulk_update_books, bulk_insert_books, bulk_save_book_offsets
from tools.scanner.tasks import process_folder_task, process_folder_covers, SUPPORTED_FORMATS, SUPPORTED_IMAGE_FORMATS, IMGDIR_VIRTUAL_FILENAME
from utils.library_scan_progress import LibraryScanProgress, count_scan_units
from tools.scanner.folder_image import clear_folder_listing_cache
from tools.scanner.sync_detector import detect_and_handle_book_movement, handle_deleted_books
from utils.scan_cancel import LibraryScanCancelWatch, ScanCancelledError

MAX_SCANNER_THREADS = 4
DB_DIR = os.path.join(MEDIA_SERVER_DIR, 'db')

# 우아한 종료 시그널 감지 플래그
stop_requested = False


# 잠금 판별·커밋 재시도는 utils/db_retry.py로 옮겼다(lazy_scanner·스케줄러와 공유).
# 예전 _commit_with_retry는 잠금 시 rollback() 후 재커밋해 쓰기를 통째로 버렸다 - 공용판은 롤백 없이 COMMIT만 재시도한다.
from utils.db_retry import is_db_locked_error as _is_db_locked_error, commit_with_retry as _commit_with_retry


# MariaDB VARCHAR(N) 컬럼과 실제 길이 제한을 맞춘 스캐너 메타데이터 필드.
# SQLite는 TEXT 컬럼이 길이 제한이 없어 조용히 통과하지만, 같은 값을 MariaDB로
# 보내면 "Data too long for column ..."(1406)으로 INSERT/UPDATE 자체가 실패한다.
# 스캔 중 사이드카(YAML/XML/JSON) 메타데이터의 author/genre 등에 길이 제한 없이
# 긁어온 값을 그대로 흘려보내던 것이 원인 — 여기서 한 곳에서 안전하게 자른다.
_METADATA_FIELD_MAX_LEN = {
    'title': 500,
    'series_name': 500,
    'author': 500,
    'isbn': 100,
    'publisher': 255,
    'release_date': 100,
    'genre': 255,
    'books_lv': 20,
    'publication_status': 10,
    'cover_artist': 500,
    'teams': 255,
    'locations': 255,
    'characters': 255,
}


def _clamp_text(value, max_len):
    s = value if isinstance(value, str) else ('' if value is None else str(value))
    return s[:max_len] if len(s) > max_len else s


def _dispatch_new_books_to_plugin_hooks(db_type, event_payload):
    """Call optional on_scan_new_books_detected hook on each enabled metadata plugin."""
    try:
        providers = MetadataFactory.get_available_providers(include_view_ui=False, include_settings_ui=False)
    except Exception as discover_err:
        print(f"[Scanner-PluginHook] provider discovery failed: {discover_err}")
        return

    for meta in providers:
        try:
            if not meta.get('enabled'):
                continue

            provider_id = meta.get('id')
            if not provider_id:
                continue

            provider = MetadataFactory.get_provider_by_id(provider_id)
            hook = getattr(provider, 'on_scan_new_books_detected', None)
            if not callable(hook):
                continue

            result = hook(db_type, dict(event_payload))
            print(f"[Scanner-PluginHook] provider={provider_id} result={result}")
        except Exception as hook_err:
            print(f"[Scanner-PluginHook] provider={meta.get('id')} failed: {hook_err}")

def _record_scan_problems(db_type, library_id, *, library_errors, trashed_paths, db_books, found_file_paths,
                          processed_paths, scope_paths, held):
    """스캔 끝(스캔 트랜잭션 커밋 후): 휴지통 이동/파일 오류를 문제로 남기고, 다시 정상이 된 대상을 해제한다."""
    if db_type not in ('general', 'adult'):
        return
    try:
        from services import scan_problem_service
        with database.connection(db_type) as problem_conn:
            problem_cursor = problem_conn.cursor()
            scan_problem_service.record_trashed(problem_cursor, db_type, library_id, trashed_paths, db_books)
            error_paths = scan_problem_service.record_scan_errors(problem_cursor, db_type, library_id, library_errors)
            scan_problem_service.reconcile(
                problem_cursor, db_type, library_id, found_file_paths=found_file_paths,
                processed_paths=processed_paths, error_paths=error_paths, scope_paths=scope_paths, held=held,
            )
    except Exception as problem_err:
        print(f"[Scanner] problem record skipped: {problem_err}")


def _scan_library_internal(conn, db_path, library_id, physical_path, force, db_type, target_paths, is_remote, threads_to_use, library_errors, path_scope=None, progress_callback=None, result_summary=None):
    cursor = conn.cursor()
    # 스캔 활동창용 진행 알림(폴더 탐색 수, 처리 완료 도서 파일 수). 콜백이 없으면 아무 일도 하지 않는다.
    progress = LibraryScanProgress(progress_callback)
    # 폴더 표지 조회 캐시(folder_image.py)를 비워서 이번 스캔이 최신 폴더 내용을 보게 한다.
    clear_folder_listing_cache()

    def log_pool_stats(tag):
        try:
            s = database.get_pool_stats(db_type)
            state = 'ready' if s.get('initialized') else 'cold'
            print(
                f"[DB-Pool] ({db_type}) [{tag}] state={state} "
                f"allocated={s['allocated']} in_use={s['in_use']} idle={s['idle']} "
                f"max={s['max_size']} util={s['utilization_pct']:.1f}%"
            )
        except Exception as e:
            print(f"[DB-Pool] ({db_type}) [{tag}] stats read failed: {e}")

    # path_scope가 주어지면(단일 경로 부분 스캔) 이동/삭제 감지 대상을 해당 하위 트리로 한정해
    # 스캔 범위 밖의 책들이 오탐으로 휴지통 처리되는 것을 방지한다.
    scope_clause = ""
    scope_params = (library_id,)
    if path_scope:
        scope_clause = " AND file_path LIKE ?"
        scope_params = (library_id, canonical_path(path_scope) + '%')

    cursor.execute(f"""
        SELECT id, file_path, has_offsets,
               cover_image, author, publisher, summary, file_mtime, file_size, banner_image
        FROM books WHERE library_id = ?{scope_clause}
    """, scope_params)
    all_rows = cursor.fetchall()
    if path_scope:
        # LIKE 'S%'는 형제 폴더('S 외전/...')와 '_'/'%'가 든 다른 이름까지 잡는다. 그 도서는 이 스캔이
        # 훑지 않으므로 "사라짐"으로 판정돼 휴지통으로 갔다 - 대상 경로 자체와 그 하위만 남긴다.
        scope_root = canonical_path(path_scope)
        scope_prefix = scope_root if scope_root.endswith('/') else scope_root + '/'
        all_rows = [
            row for row in all_rows
            if canonical_path(row['file_path']) == scope_root
            or canonical_path(row['file_path']).startswith(scope_prefix)
        ]
    db_books = {}
    db_meta_full = set()
    db_offsets_cached = set()
    db_files_cache = {}
    # 배너가 아직 없는 기존 도서 경로 집합 - 커버/메타데이터가 이미 다 채워져 있어 평소엔
    # "변경 없음"으로 스킵되는 파일이라도, 폴더에 새로 배너가 감지되면 이 집합을 근거로
    # 스킵을 풀어 배너만이라도 반영되게 한다(공유 드라이브 담당자가 나중에 배너만 추가하는
    # 흔한 시나리오 - 안 그러면 강제 재스캔 전까진 영원히 배너가 DB에 반영되지 않는다).
    db_banner_missing = set()
    for row in all_rows:
        norm_path = canonical_path(row['file_path'])
        db_books[norm_path] = row['id']
        db_files_cache[norm_path] = (row['file_mtime'] or 0.0, row['file_size'] or 0)
        if row['has_offsets'] == 1:
            db_offsets_cached.add(norm_path)
        if (row['cover_image'] and not row['cover_image'].startswith('series_') and
                row['author'] and row['publisher'] and row['summary']):
            db_meta_full.add(norm_path)
        if not row['banner_image']:
            db_banner_missing.add(norm_path)

    if path_scope:
        # 부분 스캔은 대상 폴더와 그 하위 기록만 읽는다 - 전체(모든 보관함)를 읽으면 웹훅 한 번마다 행 수에
        # 비례해 느려졌다(.21 실측 15만 행 +1.1초). '/' 다음 문자가 '0'이라 [경로/, 경로0) 범위가 정확히 하위 경로다
        # (folder_path는 기본키·이진 비교라 인덱스를 탄다).
        scope_root = canonical_path(path_scope)
        scope_prefix = scope_root if scope_root.endswith('/') else scope_root + '/'
        cursor.execute(
            "SELECT folder_path, dir_mtime, meta_mtime FROM folder_mtimes "
            "WHERE folder_path = ? OR (folder_path >= ? AND folder_path < ?)",
            (scope_root, scope_prefix, scope_prefix[:-1] + '0'),
        )
    else:
        cursor.execute("SELECT folder_path, dir_mtime, meta_mtime FROM folder_mtimes")
    db_folder_mtimes = {canonical_path(row['folder_path']): (row['dir_mtime'], row['meta_mtime']) for row in cursor.fetchall()}

    # 0. Load completely scanned folders from previous checkpoint
    # 이어하기(resume)는 전체 라이브러리 스캔 전용이다. scan-path(path_scope)는 사용자가 "이 폴더를
    # 다시 봐라"라고 명시한 요청이라, 이전 체크포인트에 남은 폴더라는 이유로 task에서 빠지면
    # force=True여도 아무것도 처리되지 않는다(나중에 추가된 kavita.yaml/새 회차가 무시되던 원인).
    scanned_folders = set()
    if not path_scope:
        cursor.execute("SELECT folder_path FROM scanner_progress WHERE library_id = ?", (str(library_id),))
        scanned_folders = set(canonical_path(row['folder_path']) for row in cursor.fetchall())
        if scanned_folders:
            print(f"[Scanner-Progress] 🔄 Previous scan progress detected ({len(scanned_folders)}folders completed). Resuming scan.")

    # 사용자 중단 요청 감시. 부분 경로 스캔(scan-path)은 짧고, 같은 카테고리의 전체 스캔에 보낸
    # 중단 요청을 대신 소비하면 안 되므로 보지 않는다.
    cancel_watch = None if path_scope else LibraryScanCancelWatch(db_type, library_id)

    def check_cancel(where, data_changed=True):
        if cancel_watch is not None:
            cancel_watch.check(where, data_changed=data_changed)

    # 1. Traverse physical folder tree and pre-collect file list
    tasks = []
    found_file_paths = set()
    traversal_errors = []

    def _walk_onerror(err):
        traversal_errors.append(str(err))
        print(f"[Scanner] os.walk traversal warning: {err}")

    print(f"[Scanner] Scanning physical folder tree...")
    folder_count = 0
    from tools.scanner.ignore_filter import IgnoreFilter
    cursor.execute("SELECT `value` FROM settings WHERE `key` = 'SCAN_IGNORE_PATTERNS'")
    ignore_row = cursor.fetchone()
    ignore_patterns_str = ignore_row['value'] if ignore_row else None
    ignore_filter = IgnoreFilter(ignore_patterns_str)

    from utils.drive_helper import is_gdrive_url
    # gdrive 링크 카테고리는 저장 시 로그인된 rclone 리모트(사본 뷰어용)가 필수다. 그 리모트로
    # 목록(lsjson 한 번)과 메타데이터(kavita.yaml 등을 로컬 미러로 sync 한 번)를 일괄로 받는다 —
    # API 키 익명 다운로드는 대형 공유 폴더에서 수백 건 만에 Google 403으로 IP 차단됐다(2026-10-22).
    # 책은 열 때 로컬 사본을 읽으므로 zip마다 Range로 오프셋을 미리 계산하지도 않는다.
    # 리모트가 없는 옛 카테고리만 예전 API 키 경로(목록/파일별 다운로드/Range 오프셋)를 쓴다.
    gdrive_view_remote = None
    gdrive_meta_dirs = None  # v_root -> 메타 미러 로컬 폴더 (리모트 경로일 때만 dict)
    gdrive_file_stats = {}  # v_root -> {filename: (수정 시각 epoch, 크기)} — 바뀌지 않은 폴더 건너뛰기용
    gdrive_scan = any(is_gdrive_url(p) for p in target_paths)
    gdrive_scan_started = time.time()
    gdrive_folder_count = 0
    if gdrive_scan:
        try:
            cursor.execute("SELECT gdrive_copy_remote, gdrive_view_local_mirror_path FROM libraries WHERE id = ?", (library_id,))
            vc_row = cursor.fetchone()
            if vc_row and vc_row['gdrive_copy_remote']:
                gdrive_view_remote = vc_row['gdrive_copy_remote']
        except Exception as e:
            print(f"[Scanner] gdrive view-copy settings lookup failed (offsets will be computed): {e}")
        if gdrive_view_remote:
            gdrive_meta_dirs = {}
            print(f"[Scanner] gdrive remote '{gdrive_view_remote}' is configured - listing/metadata via rclone, no Range offsets.")
    # 여기까지 읽은 트랜잭션을 닫고 순회를 시작한다. MariaDB는 autocommit=False라 SELECT만 해도 books의
    # 메타데이터 잠금이 커밋까지 남는데, 원격 목록 조회는 몇 분씩 걸려 그동안 books의 DDL이 전부 막혔다
    # (2026-12-28: 웹 워커 재활용 부팅이 구글 링크 스캔이 끝날 때까지 멈춤).
    _commit_with_retry(conn, 'pre-listing')
    for t_path in target_paths:
        check_cancel('folder listing', data_changed=False)
        if is_gdrive_url(t_path):
            print(f"[Scanner] Starting scan of a Google Drive remote link category: {t_path}")
            from utils.drive_helper import fetch_gdrive_folder_files, extract_gdrive_folder_id, encode_gdrive_file_id, drive_modtime_epoch
            from utils.gdrive_beta_log import beta_log
            from services.system_health_service import SystemHealthService
            listing_health = (f'gdrive_listing:{db_type}:{library_id}', f'구글 링크 목록 조회 ({db_type} 카테고리 {library_id})')
            gdrive_listing_errors = []
            g_files = None
            listing_via = 'api_key'
            t_list = time.time()
            if gdrive_view_remote:
                from utils.drive_helper import fetch_gdrive_folder_files_via_rclone
                try:
                    g_files = fetch_gdrive_folder_files_via_rclone(gdrive_view_remote, t_path)
                    listing_via = 'rclone'
                except Exception as e:
                    # 목록은 API 키로도 차단 없이 받아지므로 폴백한다. 다만 이번 스캔은 삭제 동기화를 건너뛴다.
                    print(f"[Scanner] ⚠️ rclone listing failed, falling back to the API key listing: {e}")
                    gdrive_listing_errors.append(f"rclone listing failed: {e}")
                    beta_log('scan.listing_failed', db=db_type, lib=library_id, remote=gdrive_view_remote,
                             took=time.time() - t_list, err=e)
                    SystemHealthService.record_failure(*listing_health, e)
            if g_files is None:
                g_files = fetch_gdrive_folder_files(t_path, listing_errors=gdrive_listing_errors)
            beta_log('scan.listing', db=db_type, lib=library_id, via=listing_via, files=len(g_files),
                     errors=len(gdrive_listing_errors), took=time.time() - t_list)
            if listing_via == 'rclone':
                SystemHealthService.record_success(listing_health[0])
            # 부분 목록으로 삭제 동기화를 돌리면 안 잡힌 폴더의 책이 soft-delete되므로 순회 오류로 취급한다.
            traversal_errors.extend(f"gdrive {t_path}: {err}" for err in gdrive_listing_errors)
            folder_id = extract_gdrive_folder_id(t_path) or 'gdrive_root'

            meta_mirror_root = None
            if gdrive_view_remote and folder_id != 'gdrive_root':
                from utils.drive_helper import gdrive_meta_mirror_dir, GDRIVE_META_EXTENSIONS
                if any(item.get('name', '').lower().endswith(GDRIVE_META_EXTENSIONS) for item in g_files):
                    from utils.drive_helper import refresh_gdrive_meta_mirror
                    meta_mirror_root = gdrive_meta_mirror_dir(db_type, library_id, folder_id)
                    t_meta = time.time()
                    meta_health = (f'gdrive_meta:{db_type}:{library_id}', f'구글 링크 메타데이터 받기 ({db_type} 카테고리 {library_id})')
                    try:
                        fetched, failed, mode = refresh_gdrive_meta_mirror(gdrive_view_remote, folder_id, meta_mirror_root, g_files)
                        print(f"[Scanner] gdrive metadata mirror refreshed in {time.time() - t_meta:.1f}s "
                              f"({mode}, fetched={fetched}, failed={failed}): {meta_mirror_root}")
                        beta_log('scan.meta_mirror', db=db_type, lib=library_id, mode=mode, fetched=fetched,
                                 failed=failed, took=time.time() - t_meta)
                        if failed:
                            SystemHealthService.record_failure(*meta_health, f'{failed}개 메타데이터 파일을 받지 못함 ({mode})')
                        else:
                            SystemHealthService.record_success(meta_health[0])
                    except Exception as e:
                        # 미러가 없어도 책 등록은 진행된다(메타/표지 없이) — 다음 스캔에서 다시 받는다.
                        print(f"[Scanner] ⚠️ gdrive metadata mirror sync failed: {e}")
                        beta_log('scan.meta_mirror_failed', db=db_type, lib=library_id, took=time.time() - t_meta, err=e)
                        SystemHealthService.record_failure(*meta_health, e)

            grouped_files = {}
            grouped_file_ids = {}  # v_root -> {filename: drive file_id} — 나중에 실제 바이트를 받아올 때 필요
            for item in g_files:
                fname = item.get('name')
                if not fname:
                    continue
                rel_f = item.get('rel_folder', '')
                if ignore_filter.should_ignore_file(fname, parent_path=rel_f) or ignore_filter.should_ignore_dir(rel_f):
                    continue

                if rel_f:
                    v_root = canonical_path(f"gdrive://{folder_id}/{rel_f}")
                else:
                    v_root = canonical_path(f"gdrive://{folder_id}")

                if v_root not in grouped_files:
                    grouped_files[v_root] = []
                    grouped_file_ids[v_root] = {}
                    if meta_mirror_root:
                        gdrive_meta_dirs[v_root] = os.path.join(meta_mirror_root, rel_f) if rel_f else meta_mirror_root
                grouped_files[v_root].append(fname)
                grouped_file_ids[v_root][fname] = item.get('id')
                if fname.lower().endswith(SUPPORTED_IMAGE_FORMATS) and item.get('folder_id'):
                    # 이미지 폴더 책은 볼 때 폴더째 받아야 하므로 가상 파일에 폴더 ID를 붙여둔다.
                    grouped_file_ids[v_root][IMGDIR_VIRTUAL_FILENAME] = item['folder_id']
                item_mtime = drive_modtime_epoch(item.get('modifiedTime'))
                if item_mtime is not None:
                    gdrive_file_stats.setdefault(v_root, {})[fname] = (item_mtime, int(item.get('size') or 0))

            for v_root, fnames in grouped_files.items():
                file_ids = grouped_file_ids[v_root]
                has_media = any(fn.lower().endswith(SUPPORTED_FORMATS) for fn in fnames)
                for fn in fnames:
                    if fn.lower().endswith(SUPPORTED_IMAGE_FORMATS):
                        continue  # 낱장 이미지는 책이 아니다 — 아래 이미지 폴더 가상 책으로만 등록
                    found_file_paths.add(encode_gdrive_file_id(join_canonical(v_root, fn), file_ids.get(fn)))
                if not has_media and IMGDIR_VIRTUAL_FILENAME in file_ids:
                    # 책 파일 없이 이미지만 있는 폴더(화보 등) = 책 한 권 (로컬 imgdir와 같은 규칙)
                    found_file_paths.add(encode_gdrive_file_id(
                        join_canonical(v_root, IMGDIR_VIRTUAL_FILENAME), file_ids[IMGDIR_VIRTUAL_FILENAME]))
                tasks.append((v_root, fnames, t_path, file_ids))

            progress.folder_visited(len(grouped_files))
            gdrive_folder_count += len(grouped_files)
            print(f"[Scanner] Found {len(g_files)} Google Drive remote books ({len(grouped_files)} folders)!")
            continue

        if not os.path.exists(t_path):
            print(f"[Scanner] Warning: Path does not exist, skipping: {t_path}")
            continue
        for root, dirs, files in os.walk(t_path, onerror=_walk_onerror):
            # 원격 마운트의 큰 카테고리는 이 순회만 수십 분 걸린다 - 여기서도 중단 요청을 본다.
            check_cancel('folder listing', data_changed=False)
            root = canonical_path(root)
            progress.folder_visited()

            # Local .bookoasisignore 파일 체크
            local_ig = os.path.join(root, '.bookoasisignore')
            if os.path.exists(local_ig):
                ignore_filter.load_ignore_file(local_ig, base_dir=root)

            # 디렉토리 조기 차단 (In-place dirs 제거로 하위 탐색 물리 차단) 및 스킵 로그 출력
            ignored_dirs = [d for d in dirs if ignore_filter.should_ignore_dir(d, parent_path=root)]
            for d in ignored_dirs:
                print(f"[Scanner-Ignore] 🚫 Not descending into an ignored folder: {os.path.join(root, d)}")
            dirs[:] = [d for d in dirs if d not in ignored_dirs]

            # 파일 수준 필터링 및 스킵 로그 출력
            ignored_files = [f for f in files if ignore_filter.should_ignore_file(f, parent_path=root)]
            for f in ignored_files:
                if f.lower() != '.bookoasisignore':
                    print(f"[Scanner-Ignore] 🚫 Ignored file: {os.path.join(root, f)}")
            files = [f for f in files if f not in ignored_files]

            media_files = [f for f in files if f.lower().endswith(SUPPORTED_FORMATS)]
            image_files = [f for f in files if f.lower().endswith(SUPPORTED_IMAGE_FORMATS)]
            has_imgdir_candidate = bool(image_files) and not media_files
            if not media_files and not has_imgdir_candidate:
                continue
            for f in media_files:
                found_file_paths.add(join_canonical(root, f))
            if has_imgdir_candidate:
                found_file_paths.add(join_canonical(root, IMGDIR_VIRTUAL_FILENAME))
            
            if root in scanned_folders:
                continue
                
            tasks.append((root, files, t_path, None))

    # 이동/삭제 감지는 DB를 바꾸므로 시작 전에 한 번 더 본다.
    check_cancel('before move detection', data_changed=False)

    # 순회가 부분 실패한 경우 삭제/이동 동기화를 건너뛰어 오탐 soft-delete를 방지한다.
    if traversal_errors:
        print(
            f"[Scanner] Traversal completed with {len(traversal_errors)} warning(s). "
            "Move/delete synchronization is skipped for safety."
        )
        deleted_paths = set()
    else:
        # ── [Book movement detection and history preservation layer - pre-process before thread execution] ──
        deleted_paths = detect_and_handle_book_movement(cursor, db_books, found_file_paths, db_meta_full, db_offsets_cached)
        _commit_with_retry(conn, 'pre-move-detection')

    # 카테고리 경로 밖에 있는 도서 = 경로를 빼거나 바꿔서(등록 실수 정정 등) 카테고리에서 빠진 도서.
    # 파일은 그대로 있으므로 "파일이 사라졌다"로 다루면 안 된다: 대량 사라짐 보류에 걸리고, 그 카드의
    # 휴지통 이동과 7일 비우기는 "파일이 있으면 장애로 보고 되돌린다"라서 영영 남았다.
    # 이동 감지 뒤에 가르므로 새 경로에 같은 파일이 있으면 읽기 기록은 그대로 이어진다.
    # 부분 경로 스캔은 그 하위만 보므로 해당 없다.
    out_of_scope_paths = set()
    gate_books = db_books
    if deleted_paths and not path_scope:
        scan_roots = library_scan_roots(target_paths)
        if scan_roots:
            out_of_scope_paths = {p for p in deleted_paths if not path_under_roots(p, scan_roots)}
            if out_of_scope_paths:
                gate_books = {k: v for k, v in db_books.items() if path_under_roots(k, scan_roots)}
                print(f"[Scanner-DB] {len(out_of_scope_paths)} book(s) are outside the category paths "
                      f"(path removed or changed) - trashed without the mass-missing hold "
                      f"(books already in the trash keep their trash date) "
                      f"db={db_type} library_id={library_id} roots={scan_roots}")

    # 폴더별 도서 파일 수로 전체 처리량을 확정해 진행률의 분모로 쓴다.
    progress_units = {}
    for task_root, task_files, _task_path, _task_file_ids in tasks:
        progress_units[task_root] = progress_units.get(task_root, 0) + count_scan_units(
            task_files, SUPPORTED_FORMATS, SUPPORTED_IMAGE_FORMATS
        )
    progress.start_processing(progress_units)

    # 2. Run thread pool and streaming process (as_completed)
    print(f"[Scanner] Multithread scan pool created (threads: {threads_to_use})")
    log_pool_stats('scan-start')
    
    processed_folders_count = 0
    skipped_folders_count = 0
    import json
    import threading
    import datetime
    import re
    from dotenv import load_dotenv

    cursor.execute("SELECT name, content_kind FROM libraries WHERE id = ?", (library_id,))
    lib_row = cursor.fetchone()
    _commit_with_retry(conn, 'pre-processing')  # 첫 flush까지 읽기 트랜잭션을 열어 두지 않는다 (위 pre-listing과 같은 이유)
    library_name = lib_row['name'] if lib_row else f"Lib_{library_id}"
    # 웹툰 속성 카테고리는 모든 폴더를 작품(회차 묶음)으로 보고 회차에 대표 표지를 쓴다 (series_cover_fill.py).
    from tools.scanner.series_cover_fill import WEBTOON_LIBRARY_KIND, representative_covers_by_folder
    is_webtoon_library = bool(lib_row) and str(lib_row['content_kind'] or '').strip().lower() == WEBTOON_LIBRARY_KIND
    db_folder_covers = representative_covers_by_folder(all_rows) if is_webtoon_library else None
    safe_lib_name = re.sub(r'[\\/*?:"<>|]', "", library_name)
    scan_time_str = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
    
    scan_temp_file = os.path.join(DB_DIR, f'{safe_lib_name}_{scan_time_str}.jsonl')
    
    # ── [Orphan File Cleanup] ──
    try:
        for f in os.listdir(DB_DIR):
            if f.endswith('.jsonl') and f != os.path.basename(scan_temp_file):
                try:
                    os.remove(os.path.join(DB_DIR, f))
                    print(f"[Scanner] Orphan JSONL removed: {f}")
                except Exception:
                    pass
    except Exception:
        pass

    if os.path.exists(scan_temp_file):
        os.remove(scan_temp_file)
    file_lock = threading.Lock()

    def _existing_book_ids(cur, paths):
        path_to_id = {}
        paths = list(dict.fromkeys(paths))
        for i in range(0, len(paths), 900):
            chunk = paths[i:i+900]
            placeholders = ','.join(['?']*len(chunk))
            cur.execute(f"SELECT id, file_path FROM books WHERE file_path IN ({placeholders})", chunk)
            for row in cur.fetchall():
                path_to_id[canonical_path(row['file_path'])] = row['id']
        return path_to_id

    def _build_insert_row(d):
        meta = d['merged_meta']
        title = d.get('title')
        if not title:
            title, _ = os.path.splitext(d['filename'])
        file_format = d.get('file_format') or os.path.splitext(d['filename'])[1].replace('.', '').lower()
        lib_id_int = int(d['library_id']) if d.get('library_id') is not None else None
        return (
            lib_id_int,
            _clamp_text(title, _METADATA_FIELD_MAX_LEN['title']),
            _clamp_text(d['series_name'], _METADATA_FIELD_MAX_LEN['series_name']),
            _clamp_text(meta.get('author', ''), _METADATA_FIELD_MAX_LEN['author']),
            _clamp_text(meta.get('isbn', ''), _METADATA_FIELD_MAX_LEN['isbn']),
            canonical_path(d['full_path']), file_format, 100 if file_format == 'epub' else 0,
            d['cover_image'],
            d.get('banner_image'),
            _clamp_text(meta.get('publisher', ''), _METADATA_FIELD_MAX_LEN['publisher']),
            meta.get('link',''),
            meta.get('score',0), meta.get('summary',''),
            _clamp_text(meta.get('release_date', ''), _METADATA_FIELD_MAX_LEN['release_date']),
            _clamp_text(meta.get('genre', ''), _METADATA_FIELD_MAX_LEN['genre']),
            meta.get('tags',''),
            _clamp_text(meta.get('books_lv', ''), _METADATA_FIELD_MAX_LEN['books_lv']),
            _clamp_text(meta.get('publication_status', ''), _METADATA_FIELD_MAX_LEN['publication_status']),
            _clamp_text(meta.get('cover_artist', ''), _METADATA_FIELD_MAX_LEN['cover_artist']),
            _clamp_text(meta.get('teams', ''), _METADATA_FIELD_MAX_LEN['teams']),
            _clamp_text(meta.get('locations', ''), _METADATA_FIELD_MAX_LEN['locations']),
            _clamp_text(meta.get('characters', ''), _METADATA_FIELD_MAX_LEN['characters']),
            d.get('file_mtime', 0.0), d.get('file_size', 0)
        )

    def process_batch(cur, ins_list, upd_list):
        # db_books 스냅샷은 스캔 시작 시점 기준이라, 그 사이 다른 스캔(예: 7일 지난 휴지통
        # 자동 비우기)이 row를 지웠으면 UPDATE가 0 rows로 조용히 끝나 도서가 DB에서 사라진다.
        # write 직전에 실제 존재 여부를 다시 확인해 없어진 대상은 insert(upsert)로 돌린다.
        recovered = []
        if upd_list:
            existing = _existing_book_ids(cur, [canonical_path(d['full_path']) for d in upd_list])
            still_existing = []
            for d in upd_list:
                if canonical_path(d['full_path']) in existing:
                    still_existing.append(d)
                else:
                    recovered.append(d)
                    print(
                        f"[Scanner-DB] Stale update target missing; reclassifying as insert "
                        f"db={db_type} library_id={d.get('library_id')} file_path={d['full_path']}"
                    )
            upd_list = still_existing
        ins_list = list(ins_list) + recovered

        if upd_list:
            update_data = []
            for d in upd_list:
                if d.get('is_offset_only'):
                    continue
                meta = d['merged_meta']
                score = meta.get('score', 0)
                lib_id_int = int(d['library_id']) if d.get('library_id') is not None else None
                banner_image = d.get('banner_image')
                update_data.append((
                    lib_id_int,
                    _clamp_text(d.get('series_name', ''), _METADATA_FIELD_MAX_LEN['series_name']),
                    d['cover_image'], d['cover_image'], d['cover_image'],
                    banner_image, banner_image, banner_image,
                    _clamp_text(meta.get('author', ''), _METADATA_FIELD_MAX_LEN['author']),
                    _clamp_text(meta.get('isbn', ''), _METADATA_FIELD_MAX_LEN['isbn']),
                    _clamp_text(meta.get('publisher', ''), _METADATA_FIELD_MAX_LEN['publisher']),
                    meta.get('link',''),
                    score, score, meta.get('summary',''),
                    _clamp_text(meta.get('release_date', ''), _METADATA_FIELD_MAX_LEN['release_date']),
                    _clamp_text(meta.get('genre', ''), _METADATA_FIELD_MAX_LEN['genre']),
                    meta.get('tags',''),
                    _clamp_text(meta.get('books_lv', ''), _METADATA_FIELD_MAX_LEN['books_lv']),
                    _clamp_text(meta.get('publication_status', ''), _METADATA_FIELD_MAX_LEN['publication_status']),
                    _clamp_text(meta.get('cover_artist', ''), _METADATA_FIELD_MAX_LEN['cover_artist']),
                    _clamp_text(meta.get('teams', ''), _METADATA_FIELD_MAX_LEN['teams']),
                    _clamp_text(meta.get('locations', ''), _METADATA_FIELD_MAX_LEN['locations']),
                    _clamp_text(meta.get('characters', ''), _METADATA_FIELD_MAX_LEN['characters']),
                    d.get('file_mtime', 0.0), d.get('file_size', 0),
                    canonical_path(d['full_path'])
                ))
            if update_data:
                bulk_update_books(cur, update_data, force=force)
            
        if ins_list:
            bulk_insert_books(cur, [_build_insert_row(d) for d in ins_list])

        all_paths = [canonical_path(d['full_path']) for d in ins_list + upd_list if d.get('offsets_data')]
        if all_paths:
            path_to_id = _existing_book_ids(cur, all_paths)
            offsets_to_save = []
            for d in upd_list + ins_list:
                if d.get('offsets_data'):
                    bid = path_to_id.get(canonical_path(d['full_path']))
                    if bid:
                        for off in d['offsets_data']:
                            offsets_to_save.append((bid, *off))
                            
            if offsets_to_save:
                bulk_save_book_offsets(cur, offsets_to_save)

    def _unpersisted_items(cur, items):
        existing = _existing_book_ids(cur, [canonical_path(d['full_path']) for d in items])
        return [d for d in items if canonical_path(d['full_path']) not in existing]

    pending_inserts = []
    pending_updates = []
    pending_folders = []
    detected_new_books = []
    # 이번 스캔에서 실제로 다시 처리한 파일/폴더 (문제 기록 해제 판단용 - services/scan_problem_service.reconcile)
    processed_file_paths = set()
    folder_processing_errors = []
    db_write_missing = []

    def flush_pending_data(is_final=False):
        if not pending_inserts and not pending_updates and not pending_folders:
            print(f"[Scanner-DB] Flush skipped: 0 pending items (is_final={is_final})")
            return True

        max_attempts = 20 if is_final else 15
        lock_timeout = 10.0 if is_final else 5.0
        for attempt in range(1, max_attempts + 1):
            gate_token = None
            try:
                from utils.redis_helper import redis_acquire_lock, redis_release_lock

                gate_token = redis_acquire_lock(f"lock:db_write:{db_type}", ttl=90, wait_timeout=lock_timeout)
                if not gate_token:
                    wait_sec = min(4.0, 0.25 * (2 ** (attempt - 1)))
                    print(
                        f"[Scanner-DB] DB write gate busy (attempt {attempt}/{max_attempts}, is_final={is_final}) "
                        f"db={db_type} ins={len(pending_inserts)} upd={len(pending_updates)} folders={len(pending_folders)} "
                        f"Retrying in {wait_sec:.2f}s..."
                    )
                    time.sleep(wait_sec)
                    continue

                print(
                    f"[Scanner-DB] Flush start (attempt {attempt}/{max_attempts}, is_final={is_final}) "
                    f"ins={len(pending_inserts)} upd={len(pending_updates)} folders={len(pending_folders)}"
                )
                # 0. 스냅샷 갱신: MariaDB(REPEATABLE READ, autocommit=False)에서는 이 장기 conn의
                # SELECT가 트랜잭션 시작 시점 스냅샷을 계속 보므로, 그 사이 다른 세션이 지운 row도
                # "있음"으로 보인다(UPDATE만 최신 상태에 적용돼 0 rows). commit으로 새 트랜잭션을 연다.
                conn.commit()

                # 1. DB Bulk Update
                if pending_inserts or pending_updates:
                    process_batch(cursor, pending_inserts, pending_updates)

                # 2. Scanner Progress Update
                for pf in pending_folders:
                    # 부분 스캔은 끝나도 scanner_progress를 비우지 않으므로(scan-end-cleanup 생략),
                    # 여기서 기록하면 다음 전체 스캔이 그 폴더들을 "이미 완료"로 보고 건너뛴다.
                    if not path_scope:
                        cursor.execute("INSERT OR IGNORE INTO scanner_progress (library_id, folder_path) VALUES (?, ?)", (str(library_id), pf['root']))
                    if pf.get('dir_mtime') is not None:
                        cursor.execute("INSERT OR REPLACE INTO folder_mtimes (folder_path, dir_mtime, meta_mtime) VALUES (?, ?, ?)", (pf['root'], pf['dir_mtime'], pf['meta_mtime']))

                # 3. Commit ALL at once (Atomic Transaction)
                _commit_with_retry(conn, 'flush-pending')

                # 3-1. write 후 invariant: commit 뒤(새 스냅샷) 이번 배치 대상이 모두 books에 있어야 한다.
                # 없으면 insert(upsert)로 1회 재기록하고, 그래도 없으면 스캔 끝에서 처리한다
                # (여기서 예외를 올리면 non-final flush의 except 분기가 배치를 통째로 버린다).
                if pending_inserts or pending_updates:
                    retry_items = _unpersisted_items(cursor, pending_inserts + pending_updates)
                    if retry_items:
                        process_batch(cursor, retry_items, [])
                        _commit_with_retry(conn, 'flush-pending-recover')
                        still_missing = _unpersisted_items(cursor, retry_items)
                        for d in retry_items:
                            if d not in still_missing:
                                print(f"[Scanner-DB] Recovered missing book row via upsert file_path={d['full_path']}")
                        if still_missing:
                            batch_missing = [canonical_path(d['full_path']) for d in still_missing]
                            db_write_missing.extend(batch_missing)
                            print(f"[Scanner ERROR] DB write invariant failed missing_paths={batch_missing}")
                        conn.commit()
                time.sleep(0.05)

                # 4. Append to JSONL log
                if pending_inserts or pending_updates:
                    with file_lock:
                        with open(scan_temp_file, 'a', encoding='utf-8') as f:
                            for item in pending_inserts:
                                f.write(json.dumps(item, ensure_ascii=False) + '\n')
                            for item in pending_updates:
                                f.write(json.dumps(item, ensure_ascii=False) + '\n')

                pending_inserts.clear()
                pending_updates.clear()
                pending_folders.clear()
                print(
                    f"[Scanner-DB] Flush success (attempt {attempt}/{max_attempts}, is_final={is_final}) "
                    f"remaining_ins={len(pending_inserts)} remaining_upd={len(pending_updates)} remaining_folders={len(pending_folders)}"
                )

                # 5. WAL checkpoint (PASSIVE) for SQLite mode only
                if hasattr(conn, 'execute') and not hasattr(conn, '_cursor'):
                    try:
                        conn.execute("PRAGMA wal_checkpoint(PASSIVE);")
                    except Exception:
                        pass

                return True
            except Exception as e:
                try:
                    conn.rollback()
                except Exception:
                    pass
                if _is_db_locked_error(e) and attempt < max_attempts:
                    wait_sec = min(4.0, 0.25 * (2 ** (attempt - 1)))
                    print(
                        f"[Scanner-DB] Flush locked (attempt {attempt}/{max_attempts}, is_final={is_final}) "
                        f"ins={len(pending_inserts)} upd={len(pending_updates)} folders={len(pending_folders)} "
                        f"Retrying in {wait_sec:.2f}s..."
                    )
                    time.sleep(wait_sec)
                    continue
                print(
                    f"[Scanner ERROR] Flush failed after attempt {attempt}/{max_attempts}: {e} "
                    f"ins={len(pending_inserts)} upd={len(pending_updates)} folders={len(pending_folders)}"
                )
                if not is_final:
                    # 락 경합이 아닌 영구적 오류(예: "Data too long for column ..." 같은
                    # 데이터 오류)는 아무리 다음 체크포인트로 미뤄도 절대 저절로 풀리지
                    # 않는다. 예전에는 이런 경우도 "락 경합" 문구로 잘못 로그하고 그냥
                    # pending 버퍼를 비우지 않은 채 True(성공)를 반환해버려서, 같은 배치가
                    # 다음 체크포인트마다 같은 이유로 계속 실패를 반복하면서도 겉으로는 정상
                    # 진행되는 것처럼 보이는 문제가 있었다(그 시점 이후 신규/변경 도서가
                    # 전부 조용히 DB에 반영 안 됨 — 스캔 하나 전체가 사실상 죽어버림).
                    # 이제는 이 배치만 명시적으로 버려서 그 오염이 이후 배치까지 전파되지
                    # 않게 하고, 로그도 실제 원인 그대로 남긴 뒤 스캔 자체는 계속 진행한다
                    # (한 폴더의 데이터 문제로 라이브러리 전체 스캔을 중단시키지 않기 위해).
                    dropped_ins, dropped_upd, dropped_folders = len(pending_inserts), len(pending_updates), len(pending_folders)
                    pending_inserts.clear()
                    pending_updates.clear()
                    pending_folders.clear()
                    print(
                        f"[Scanner ERROR] Non-retryable flush failure — dropping this batch "
                        f"({dropped_ins} ins, {dropped_upd} upd, {dropped_folders} folders) and continuing scan. "
                        f"Affected files were NOT saved to the DB this run: {e}"
                    )
                    return True
                return False
            finally:
                if gate_token:
                    try:
                        redis_release_lock(f"lock:db_write:{db_type}", gate_token)
                    except Exception:
                        pass

        if not is_final:
            print(
                f"[Scanner-DB] ⚠️ Mid-scan flush deferred due to lock contention after {max_attempts} attempts. "
                f"Holding pending items ({len(pending_inserts)} ins, {len(pending_updates)} upd, {len(pending_folders)} folders) for next checkpoint."
            )
            return True

        return False

    def cleanup_jsonl_file():
        load_dotenv()
        if str(os.getenv('SCAN_JSONL_REMOVE', 'true')).strip().lower() == 'false':
            try:
                log_jsonl_dir = os.path.join(MEDIA_SERVER_DIR, 'logs', 'jsonl')
                os.makedirs(log_jsonl_dir, exist_ok=True)
                import shutil
                if os.path.exists(scan_temp_file):
                    shutil.move(scan_temp_file, os.path.join(log_jsonl_dir, os.path.basename(scan_temp_file)))
                    print(f"[Scanner] JSONL debug file saved to: {os.path.join(log_jsonl_dir, os.path.basename(scan_temp_file))}")
            except Exception as e:
                print(f"[Scanner ERROR] Failed to move JSONL file: {e}")
        else:
            try:
                if os.path.exists(scan_temp_file):
                    os.remove(scan_temp_file)
            except Exception:
                pass

    with ThreadPoolExecutor(max_workers=threads_to_use) as executor:
        futures = {
            executor.submit(process_folder_task, root, files, force, db_meta_full, db_offsets_cached, db_folder_mtimes, is_remote, library_id, db_files_cache, t_path, file_ids, db_type, db_books, gdrive_meta_dirs, gdrive_file_stats, db_folder_covers): root
            for root, files, t_path, file_ids in tasks
        }
        
        for fut in as_completed(futures):
            if stop_requested:
                print("[Scanner] ⚠️ Scan stop request (SIGTERM/SIGINT) detected. Leaving the loop, writing only the changes so far to the DB and finishing.")
                # 모든 폴더를 미리 submit 했으므로 버리지 않으면 with 블록 종료(shutdown(wait=True))가
                # 남은 폴더를 전부 처리할 때까지 기다린다.
                executor.shutdown(wait=False, cancel_futures=True)
                break
            # 중단 확인은 루프 맨 앞에서 한다: 아래의 "변경 없음" continue 뒤에 두면 재스캔에서는
            # 거의 확인하지 않았다.
            try:
                check_cancel('folder processing')
            except ScanCancelledError:
                # 아직 시작하지 않은 폴더 작업을 버린다 - 실행 중인 폴더(최대 스레드 수)만 마저 끝난다.
                executor.shutdown(wait=False, cancel_futures=True)
                print(f"[Scanner-Cancel] 🛑 Aborting scan. (Completed folders: {processed_folders_count} folders)")
                log_pool_stats('cancel-abort')
                # 지금까지 처리한 폴더는 저장해 두면(scanner_progress) 다음 스캔이 이어서 진행한다.
                if not flush_pending_data():
                    raise RuntimeError('Scanner flush failed while processing cancel request.')
                cleanup_jsonl_file()
                raise
            root_folder = futures[fut]
            # 결과 처리 방식(변경 없음 건너뜀/정상/예외)과 상관없이 이 폴더는 처리가 끝났다.
            progress.finish(root_folder)
            try:
                res = fut.result()

                if not res:
                    # process_folder_task()가 None을 반환하는 것은 예외가 아니라
                    # "Ultra-fast skip" 등으로 처리할 변경점이 없다는 정상 조기 종료다.
                    processed_folders_count += 1
                    skipped_folders_count += 1
                    continue

                processed_file_paths.add(root_folder)
                dir_mtime = res.get('dir_mtime')
                meta_mtime = res.get('meta_mtime')
                merged_meta = res['merged_meta']
                if 'errors' in res and res['errors']:
                    library_errors.extend(res['errors'])

                batch_item_count = 0
                for item in res['results']:
                    full_path = item['full_path']
                    # 이 파일 자체(커버/오프셋/메타)는 변경이 없어 평소엔 건너뛰지만, 이번 스캔에서
                    # 배너가 새로 감지됐고 DB에는 아직 배너가 없는 기존 도서라면 스킵을 풀어
                    # 배너만이라도 반영한다.
                    banner_only_update = bool(item.get('banner_image')) and full_path in db_banner_missing
                    if item['skip'] and not banner_only_update:
                        continue
                    processed_file_paths.add(full_path)

                    filename = item['filename']
                    file_format = item['file_format']
                    series_name = item['series_name']
                    title = item.get('title')
                    cover_image = item['cover_image']
                    banner_image = item.get('banner_image')
                    offsets_data = item['offsets_data']
                    is_offset_only = item.get('offset_only', False)

                    if full_path in db_books:
                        pending_updates.append({
                            "action": "update", "library_id": library_id, "is_offset_only": is_offset_only, "full_path": full_path,
                            "cover_image": cover_image, "banner_image": banner_image, "merged_meta": merged_meta, "offsets_data": offsets_data,
                            "filename": filename, "series_name": series_name, "file_mtime": item.get('file_mtime', 0.0), "file_size": item.get('file_size', 0),
                            # write 직전 row가 사라진 경우 insert로 재분류할 때 필요 (process_batch 참조)
                            "file_format": file_format, "title": title
                        })
                    else:
                        pending_inserts.append({
                            "action": "insert", "library_id": library_id, "full_path": full_path,
                            "filename": filename, "file_format": file_format, "series_name": series_name,
                            "title": title,
                            "cover_image": cover_image, "banner_image": banner_image, "merged_meta": merged_meta, "offsets_data": offsets_data,
                            "file_mtime": item.get('file_mtime', 0.0), "file_size": item.get('file_size', 0)
                        })
                        detected_new_books.append({
                            'title': title or os.path.splitext(filename)[0],
                            'file_path': full_path,
                            'series_name': series_name,
                            'author': (merged_meta.get('author') if isinstance(merged_meta, dict) else '') or '',
                            'publisher': (merged_meta.get('publisher') if isinstance(merged_meta, dict) else '') or '',
                            'format': file_format,
                        })
                        print(f"[Scanner-Process] Found new book: {filename} (Series: {series_name})")
                    batch_item_count += 1

                if batch_item_count > 0:
                    # ── [GIL Throttling] ──
                    time.sleep(0.01 * min(batch_item_count, 5))

                del res

                # 락 경쟁 최소화 최적화: 폴더의 수정 시간(mtime)이 DB 캐시와 완전히 일치하고,
                # 해당 폴더 내에서 새로 추가되거나 변경된 도서(ins/upd)가 전혀 없다면
                # 불필요한 folder_mtimes 갱신 및 scanner_progress DB 쓰기를 건너뜁니다.
                has_actual_changes = (batch_item_count > 0)
                cached_mtimes = db_folder_mtimes.get(root_folder)
                mtimes_match = False
                if cached_mtimes:
                    cached_dir_mtime, cached_meta_mtime = cached_mtimes
                    if cached_dir_mtime == dir_mtime and cached_meta_mtime == meta_mtime:
                        mtimes_match = True
                
                if has_actual_changes or not mtimes_match:
                    pending_folders.append({
                        'root': root_folder,
                        'dir_mtime': dir_mtime,
                        'meta_mtime': meta_mtime
                    })
                
                processed_folders_count += 1

            except Exception as e:
                print(f"[Scanner-DEBUG-Pool] ❌ Folder '{root_folder}' processing exception: {e}")
                folder_processing_errors.append({
                    'file_path': root_folder,
                    'error_type': 'FolderProcessingError',
                    'message': str(e)
                })
                if path_scope:
                    # 부분 경로 스캔(scan-path)은 대상 폴더 처리 실패를 삼키지 않고
                    # 상위로 전달해 API가 성공 응답을 반환하지 않도록 한다.
                    raise RuntimeError(f"부분 경로 스캔 실패: {folder_processing_errors}") from e
                continue

            if processed_folders_count % 20 == 0:
                log_pool_stats(f'progress-{processed_folders_count}')
            
            # Hybrid Flush Trigger
            if (len(pending_inserts) + len(pending_updates) >= 100) or len(pending_folders) >= 50:
                if not flush_pending_data():
                    raise RuntimeError('Scanner flush failed due to persistent DB contention.')

            if processed_folders_count % 50 == 0:
                gc.collect()

            # Self-exit for real-time OOM prevention
            if check_memory_exceeded(db_type=db_type):
                print(f"[Scanner-Memory] 🛑 Emergency pause due to memory limit. (Progress: {processed_folders_count} folders applied)")
                log_pool_stats('memory-emergency')
                if not flush_pending_data():
                    raise RuntimeError('Scanner flush failed during memory emergency handling.')
                try:
                    task_key = f"library_scan_{db_type}_{library_id}"
                    with database.connection('general') as _exit_conn:
                        _exit_cur = _exit_conn.cursor()
                        _exit_cur.execute(
                            "UPDATE scanner_tasks SET status = 'exit_pending', stage = 'Paused due to memory limit (Auto-Resuming...)' WHERE task_key = ? AND status = 'running'",
                            (task_key,)
                        )
                        _exit_conn.commit()
                        _exit_conn.close()
                except Exception as _ex_err:
                    print(f"[Scanner-Memory Warning] Failed to update task exit status: {_ex_err}")
                try:
                    conn.close()
                except Exception:
                    pass
                cleanup_jsonl_file()
                worker_script = os.path.join(MEDIA_SERVER_DIR, 'tools', 'scanner_worker.py')
                print(f"[Scanner-Memory] Restarting worker process for auto-resume: {worker_script}", flush=True)
                os.execv(sys.executable, [sys.executable, worker_script])

        # Final flush for any remaining data at the end of the loop
        print(
            f"[Scanner-DB] Final flush begin db={db_type} library_id={library_id} "
            f"pending_ins={len(pending_inserts)} pending_upd={len(pending_updates)} pending_folders={len(pending_folders)}"
        )
        if not flush_pending_data(is_final=True):
            raise RuntimeError('Scanner final flush failed due to persistent DB contention.')
        print(f"[Scanner-DB] Final flush done db={db_type} library_id={library_id}")
        # 삭제 동기화가 안전 차단으로 중단돼도(아래 return) 이미 등록된 새 도서 수는 남긴다.
        if result_summary is not None:
            result_summary['new_books'] = len(detected_new_books)
        log_pool_stats('scan-final-flush')
        cleanup_jsonl_file()

    if db_write_missing:
        if path_scope:
            # 부분 경로 스캔은 "파일 처리 성공 + DB row 없음"을 성공 응답으로 숨기지 않는다.
            raise RuntimeError(f"부분 경로 스캔 DB 등록 실패 (books row 누락): {db_write_missing}")
        for missing_path in db_write_missing:
            library_errors.append({
                'file_path': missing_path,
                'error_type': 'DBWriteInvariantError',
                'message': 'Book row missing after scanner write (update/insert both failed to persist)'
            })


    # 3. Real-time deletion monitoring: Remove book info disappeared from file system
    # 대량 사라짐/루트 접근 불가면 이번 스캔은 휴지통 이동을 보류한다 (services/scan_problem_service.py).
    # 문제 기록은 general DB에 쓰므로(SQLite면 같은 파일일 수 있음) 열린 쓰기 트랜잭션 없이 판단한다.
    _commit_with_retry(conn, 'pre-deletion-gate')
    from services import scan_problem_service
    # 대량 사라짐 판정은 카테고리 경로 안의 도서로만 한다(경로 밖 도서는 위에서 따로 가름).
    in_scope_deleted_paths = set(deleted_paths) - out_of_scope_paths
    deletion_ok, deletion_held, newly_missing_paths = scan_problem_service.gate_deletions(
        cursor, db_type, library_id, in_scope_deleted_paths, gate_books, target_paths, len(found_file_paths)
    )
    # 휴지통 이동 자체는 기존과 같은 목록(deleted_paths)으로 한다 - 문제 기록만 새로 사라진 도서로 남긴다.
    trashed_paths = set(newly_missing_paths) if deletion_ok else set()
    print(f"[Scanner-DB] Deletion sync begin db={db_type} library_id={library_id} held={deletion_held}")
    if deletion_held == 'root':
        print(f"[Scanner-DB] Deletion sync skipped (library root unreachable) db={db_type} library_id={library_id}")
    elif not handle_deleted_books(cursor, db_books, (in_scope_deleted_paths if deletion_ok else set()) | out_of_scope_paths,
                                  target_paths, found_file_paths):
        print(f"[Scanner-DB] Deletion sync aborted db={db_type} library_id={library_id}")
        # 중단 전에 실행된 복구(다시 발견된 도서) UPDATE는 맞는 결과이므로 남긴다.
        _commit_with_retry(conn, 'deletion-sync-restore')
        conn.close()
        return
    # 삭제/복구 결과는 여기서 바로 커밋한다. 아래 scan-end-cleanup은 전체 스캔에서만 돌기 때문에,
    # 거기에 기대면 부분 스캔(scan-path)의 휴지통 이동이 conn.close()의 rollback으로 사라진다
    # (이전 파일명 도서가 목록에 남음). 전체 스캔도 cleanup 잠금 실패 시 같은 이유로 잃는다.
    _commit_with_retry(conn, 'deletion-sync')
    print(f"[Scanner-DB] Deletion sync done db={db_type} library_id={library_id}")
    if is_webtoon_library:
        try:
            from tools.scanner.series_cover_fill import fill_missing_series_covers
            if fill_missing_series_covers(cursor, library_id):
                _commit_with_retry(conn, 'webtoon-cover-fill')
        except Exception as fill_err:
            print(f"[Scanner-Webtoon] ⚠️ Episode cover fill skipped: {fill_err}")
    if gdrive_scan:
        from utils.gdrive_beta_log import beta_log
        beta_log('scan.summary', db=db_type, lib=library_id, folders=gdrive_folder_count,
                 skipped=skipped_folders_count, processed=processed_folders_count - skipped_folders_count,
                 new=len(detected_new_books), removed=len(trashed_paths), deletion_held=deletion_held or 'no',
                 traversal_errors=len(traversal_errors), took=time.time() - gdrive_scan_started)

    # Initialize checkpoint of library upon successful completion
    # path_scope가 있는 부분 스캔(scan-path)은 전체 라이브러리의 scanner_progress/scan_status를
    # 건드리지 않는다. 동시에 전체 스캔이 진행 중일 때 부분 스캔이 먼저 끝나면서
    # 전체 스캔의 진행 상태(scanning)와 진행 목록을 지워버리는 것을 방지하기 위함이다.
    if path_scope:
        print(f"[Scanner-DB] scan-end-cleanup skipped (partial path_scope scan) db={db_type} library_id={library_id}")
    else:
        print(f"[Scanner-DB] scan-end-cleanup commit begin db={db_type} library_id={library_id}")
        end_gate_token = None
        try:
            from utils.redis_helper import redis_acquire_lock, redis_release_lock

            end_gate_token = redis_acquire_lock(f"lock:db_write:{db_type}", ttl=90, wait_timeout=5.0)
            if not end_gate_token:
                raise RuntimeError(f"scan-end-cleanup db write gate busy for db_type={db_type}")
            cursor.execute("DELETE FROM scanner_progress WHERE library_id = ?", (str(library_id),))
            cursor.execute("""
                UPDATE libraries
                SET scan_status = 'ready',
                    last_scanned_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (library_id,))
            _commit_with_retry(conn, 'scan-end-cleanup')
        finally:
            if end_gate_token:
                try:
                    redis_release_lock(f"lock:db_write:{db_type}", end_gate_token)
                except Exception:
                    pass
        print(f"[Scanner-DB] scan-end-cleanup commit done db={db_type} library_id={library_id}")
    conn.close()
    log_pool_stats('scan-end')
    gc.collect()

    # Save scan result error reports
    if folder_processing_errors:
        library_errors.extend(folder_processing_errors)
    _record_scan_problems(
        db_type, library_id, library_errors=library_errors, trashed_paths=trashed_paths, db_books=db_books,
        found_file_paths=found_file_paths, processed_paths=processed_file_paths,
        scope_paths=[path_scope] if path_scope else target_paths, held=deletion_held,
    )
    report_file = None
    if library_errors:
        try:
            from utils.report_helper import save_scan_report
            report_file = save_scan_report(library_id, library_errors, db_type=db_type)
        except Exception as report_err:
            print(f"[Scanner ERROR] Scan report save failed: {report_err}")
    if result_summary is not None:
        result_summary.update({
            'new_books': len(detected_new_books),
            'errors': len(library_errors),
            'report_file': report_file,
        })

    if detected_new_books:
        def _async_event_worker(books, target_db, lib_id, lib_name):
            try:
                sample = [b['title'] for b in books[:10]]
                event_payload = {
                    'db_type': target_db,
                    'library_id': lib_id,
                    'library_name': lib_name,
                    'new_books_count': len(books),
                    'sample_titles': sample,
                }
                try:
                    dispatch_webhook_event('scan.new_books_detected', event_payload)
                except Exception as hook_err:
                    print(f"[Scanner-Webhook] dispatch failed: {hook_err}")

                # 커뮤니티 표준 이벤트: book.new (신규 도서별 개별 발행)
                try:
                    for book in books:
                        metadata = {
                            'type': 'book',
                            'format': (book.get('format') or '').lower(),
                            'title': book.get('title') or '',
                            'author': book.get('author') or '',
                            'publisher': book.get('publisher') or '',
                            'series': book.get('series_name') or None,
                            'seriesIndex': None,
                            'progress': 0,
                            'totalPages': None,
                            'currentLocation': None,
                            'addedAt': int(time.time()),
                        }
                        payload = build_book_event_payload('book.new', metadata=metadata, user=False)
                        dispatch_standard_book_event(payload)
                except Exception as hook_err:
                    print(f"[Scanner-Webhook] standard book.new dispatch failed: {hook_err}")

                _dispatch_new_books_to_plugin_hooks(target_db, event_payload)
            except Exception as async_err:
                print(f"[Scanner-AsyncEvent ERROR] Failed to dispatch scan events: {async_err}")

        dispatch_thread = threading.Thread(
            target=_async_event_worker,
            args=(detected_new_books, db_type, library_id, library_name),
            daemon=True
        )
        dispatch_thread.start()


def _scan_library_covers_only_internal(conn, db_path, library_id, physical_path, target_paths, db_type, cancel_watch=None):
    cursor = conn.cursor()

    cursor.execute("""
        SELECT id, file_path, series_name
        FROM books WHERE library_id = ?
    """, (library_id,))
    rows = cursor.fetchall()
    _commit_with_retry(conn, 'cover-scan-read')  # 표지 추출 내내 books를 잠가 두지 않는다 (pre-listing과 같은 이유)

    if not rows:
        print(f"[Scanner-Covers] No books to scan.")
        return

    is_remote = any(is_remote_path(p) for p in target_paths)

    # Group by folder (share first successful cover in folder as shared_cover_image)
    from collections import defaultdict
    from utils.sort_helper import natural_sort_key
    
    folder_groups = defaultdict(list)
    for row in rows:
        parent_dir = os.path.dirname(row['file_path'])
        folder_groups[parent_dir].append(row)
    
    # Sort files in each folder by title
    for parent_dir in folder_groups:
        folder_groups[parent_dir].sort(key=lambda r: natural_sort_key(r['file_path']))

    print(f"[Scanner-Covers] Folder-level cover extraction started (total {len(folder_groups)} folders, {len(rows)} books)")
    
    all_results = []
    cancelled_by = None
    with ThreadPoolExecutor(max_workers=MAX_SCANNER_THREADS) as executor:
        futures = {
            executor.submit(process_folder_covers, parent_dir, folder_rows, is_remote, library_id): parent_dir
            for parent_dir, folder_rows in folder_groups.items()
        }
        for fut in as_completed(futures):
            res = fut.result()
            if res:
                all_results.extend(res)
            if cancel_watch is not None:
                try:
                    cancel_watch.check('cover-only scan')
                except ScanCancelledError as cancel_err:
                    # Drop the folders not started yet; the ones running finish (their files are
                    # already being written) and their results are kept below.
                    cancelled_by = cancel_err
                    executor.shutdown(wait=True, cancel_futures=True)
                    for other in futures:
                        if other is not fut and other.done() and not other.cancelled() and other.exception() is None:
                            other_res = other.result()
                            if other_res:
                                all_results.extend(other_res)
                    break

    if cancelled_by is not None:
        print(f"[Scanner-Covers] Cancelled. Saving covers already extracted ({len(all_results)} books)...")
    else:
        print(f"[Scanner-Covers] Extraction completed. Bulk updating DB covers and timestamps...")
    processed_count = 0
    for book_id, cover_image in all_results:
        if cover_image:
            cursor.execute("""
                UPDATE books SET 
                    cover_image = ?,
                    cover_updated_at = CURRENT_TIMESTAMP
                WHERE id = ?
            """, (cover_image, book_id))
            processed_count += 1
            
    _commit_with_retry(conn, 'cover-only-scan')
    if cancelled_by is not None:
        print(f"[Scanner-Covers] Cover-only scan cancelled ({processed_count} covers updated before stop)")
        cancelled_by.data_changed = processed_count > 0
        raise cancelled_by
    print(f"[Scanner-Covers] Cover-only scan finally completed! (total {processed_count} covers updated)")

