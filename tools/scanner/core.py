# -*- coding: utf-8 -*-
import os
import sys
import time

MEDIA_SERVER_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
if MEDIA_SERVER_DIR not in sys.path:
    sys.path.append(MEDIA_SERVER_DIR)

import gc
import database
from tools.scanner.logger import scanner_print_control_decorator
from tools.scanner.engine import _scan_library_internal, _scan_library_covers_only_internal, MAX_SCANNER_THREADS
from tools.scanner.sync_detector import detect_and_handle_book_movement, handle_deleted_books
from tools.scanner.vfs import trigger_vfs_refresh
from utils.drive_helper import is_remote_path

DB_DIR = os.path.join(MEDIA_SERVER_DIR, 'db')
DB_GENERAL_PATH = os.path.join(DB_DIR, 'media_general.db')
DB_ADULT_PATH = os.path.join(DB_DIR, 'media_adult.db')
DB_AUDIOBOOK_PATH = os.path.join(DB_DIR, 'media_audiobook.db')
DB_VIDEO_PATH = os.path.join(DB_DIR, 'media_video.db')


def _is_hdd_aggressive_warmup_enabled(db_type):
    try:
        from repositories.settings_repository import SettingsRepository
        val = SettingsRepository.get_value('HDD_AGGRESSIVE_WARMUP')
        return bool(val and str(val).strip() == '1')
    except Exception as e:
        print(f"[Scanner-WakeUp] Failed to read the HDD warm-up setting, using the default (OFF): {e}")
        return False


def _aggressive_warmup_path(path):
    start_ts = time.perf_counter()
    warmed_entries = 0
    try:
        first_dir = None
        with os.scandir(path) as it:
            for idx, entry in enumerate(it):
                try:
                    entry.stat(follow_symlinks=False)
                    warmed_entries += 1
                except Exception:
                    pass
                if first_dir is None:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            first_dir = entry.path
                    except Exception:
                        pass
                if idx >= 19:
                    break

        if first_dir and os.path.exists(first_dir):
            with os.scandir(first_dir) as child_it:
                for j, child in enumerate(child_it):
                    try:
                        child.stat(follow_symlinks=False)
                        warmed_entries += 1
                    except Exception:
                        pass
                    if j >= 9:
                        break

        elapsed_ms = (time.perf_counter() - start_ts) * 1000.0
        print(f"[Scanner-WakeUp] Aggressive warm-up done: path='{path}', touched={warmed_entries}, elapsed={elapsed_ms:.1f}ms")
    except Exception as e:
        print(f"[Scanner-WakeUp] Exception during aggressive warm-up (ignored): {e}")

def _run_db_self_recovery(db_type):
    import subprocess
    import sqlite3
    db_file_name = f"media_{db_type}.db"
    db_full_path = os.path.join(DB_DIR, db_file_name)
    recovery_script = os.path.join(MEDIA_SERVER_DIR, 'tools', 'db_recovery.py')
    print(f"[Scanner-SelfHealing] 🚨 Running db_recovery.py for {db_full_path}...")
    try:
        res = subprocess.run([sys.executable, recovery_script, '--db', db_full_path, '--yes'], capture_output=True, text=True, timeout=300)
        print(f"[Scanner-SelfHealing] Recovery exit code: {res.returncode}")
        if res.stdout:
            print(f"[Scanner-SelfHealing] Output:\n{res.stdout}")
    except Exception as rec_err:
        print(f"[Scanner-SelfHealing ERROR] Auto recovery failed: {rec_err}")

def _save_report_unless_saved(library_id, library_errors, result_summary, db_type='general'):
    """엔진이 끝까지 돌면 리포트를 이미 저장하고 result_summary에 남긴다 - 같은 오류로 두 번 저장하지 않는다.

    엔진이 중간에 return한 경우(취소, 삭제 동기화 안전 차단 등)에만 여기서 저장한다."""
    if not library_errors:
        return
    if 'errors' in result_summary:
        return
    try:
        from utils.report_helper import save_scan_report
        result_summary['report_file'] = save_scan_report(library_id, library_errors, db_type=db_type)
        result_summary['errors'] = len(library_errors)
    except Exception as report_err:
        print(f"[Scanner ERROR] Scan report save failed: {report_err}")


@scanner_print_control_decorator
def scan_library(db_path, library_id, physical_path, force=False, skip_vfs_refresh=False, progress_callback=None):
    """Scan library path and sync DB with file system (force full reindex if force=True).

    progress_callback(phase, **details): 스캔 활동창용 진행 알림(utils/library_scan_progress.py). 선택 사항."""
    print(f"🚀🚀🚀 [ScannerEngine] Core scan_library EXECUTING! DB Path={db_path}, Library ID={library_id}, Path='{physical_path}', Force={force}")
    
    library_errors = []
    
    target_paths = [p.strip() for p in str(physical_path).replace('\r', '').split('\n') if p.strip()]
    if not target_paths:
        raise ValueError("스캔 경로 정보가 입력되지 않았습니다.")

    db_type = (
        'audiobook' if 'audiobook' in os.path.basename(db_path) else
        'video' if 'video' in os.path.basename(db_path) else
        'adult' if 'adult' in os.path.basename(db_path) else
        'general'
    )
    is_remote = any(is_remote_path(p) for p in target_paths)
    hdd_aggressive_warmup = _is_hdd_aggressive_warmup_enabled(db_type)
    use_aggressive_warmup = bool(hdd_aggressive_warmup and not is_remote)
    max_attempts = 6 if use_aggressive_warmup else 3
    retry_delay_sec = 3.0 if use_aggressive_warmup else 1.0

    print(f"[Scanner-WakeUp] db_type={db_type}, mode={'aggressive' if use_aggressive_warmup else 'normal'} (remote={is_remote}, setting={hdd_aggressive_warmup})")

    # ── [HDD/NAS Wake-up & Path Validation] ──
    from utils.drive_helper import is_gdrive_url
    failed_paths = []
    
    for path in target_paths:
        if is_gdrive_url(path):
            print(f"[Scanner-WakeUp] Google Drive web share link detected: '{path}'. Skipping the local disk wake-up check.")
            continue

        path_accessible = False
        last_error_msg = ""
        for attempt in range(1, max_attempts + 1):
            try:
                # os.path.exists()를 트리거하여 하드디스크 스핀업(Spin-up) 및 네트워크 세션 연결 유도
                if os.path.exists(path):
                    path_accessible = True
                    if use_aggressive_warmup:
                        _aggressive_warmup_path(path)
                    break
                else:
                    last_error_msg = "경로를 찾을 수 없거나 마운트 해제 상태입니다."
            except Exception as e:
                last_error_msg = str(e)
            
            print(f"[Scanner-WakeUp] '{path}' is not ready yet (attempt {attempt}/{max_attempts}). Retrying in {retry_delay_sec:.1f}s... reason: {last_error_msg}")
            time.sleep(retry_delay_sec)
            
        if not path_accessible:
            failed_paths.append((path, last_error_msg))

    if failed_paths:
        from services.scan_problem_service import ROOT_UNREACHABLE_MARKER, report_root_unreachable
        err_details = [f"'{p}' (사유: {msg})" for p, msg in failed_paths]
        err_msg = f"{ROOT_UNREACHABLE_MARKER} 스캔 대상 경로 접근 실패 (HDD/NAS Wake-up 실패): " + ", ".join(err_details)
        print(f"[Scanner-WakeUp ERROR] {err_msg}")
        # 루트 접근 불가 - 알림센터 "원격 드라이브 연결 끊김" 카드로 남는다(순단이면 유예 시간 안에 해제되어
        # 보이지 않는다). 도서는 다음 스캔이 삭제 판정 단계까지 정상 진행되면, 오디오북/영상은 다음 스캔이
        # 루트에 접근하면 자동으로 해제된다.
        report_root_unreachable(db_type, library_id, failed_paths)
        raise FileNotFoundError(err_msg)

    if db_type in ('audiobook', 'video'):
        # 도서 스캔은 reconcile()이 해제하지만, 오디오북/영상 파이프라인엔 그 단계가 없어 여기서 해제한다
        from services.problem_service import ProblemService
        from services.scan_problem_service import CODE_REMOTE_UNAVAILABLE
        ProblemService.resolve(CODE_REMOTE_UNAVAILABLE, 'library', library_id, db_type=db_type)

    if not skip_vfs_refresh:
        trigger_vfs_refresh(db_path, library_id, physical_path)

    if db_type == 'audiobook':
        print(f"[Scanner-Audiobook] 🎧 Triggering audiobook dedicated scanner pipeline for library_id={library_id}...")
        from services.audiobook_scanner import scan_audiobook_library
        from utils.scan_cancel import LibraryScanCancelWatch
        cancel_watch = LibraryScanCancelWatch(db_type, library_id)
        for target_p in target_paths:
            scan_audiobook_library(target_p, library_id=library_id, force=force, cancel_watch=cancel_watch)
        print(f"[Scanner-Audiobook] 🎧 Audiobook scan completed for library_id={library_id}")
        return

    if db_type == 'video':
        print(f"[Scanner-Video] 🎬 Triggering video dedicated scanner pipeline for library_id={library_id}...")
        from services.video_scanner import scan_video_library, scan_video_library_gdrive
        from utils.scan_cancel import LibraryScanCancelWatch
        cancel_watch = LibraryScanCancelWatch(db_type, library_id)
        for target_p in target_paths:
            if is_gdrive_url(target_p):
                # 구글 드라이브 공유 링크 줄(GDRIVE_LINK_BETA): 카테고리 리모트로 목록·메타·포스터만 받아 등록
                scan_video_library_gdrive(target_p, library_id=library_id, force=force, cancel_watch=cancel_watch)
            else:
                scan_video_library(target_p, library_id=library_id, force=force, cancel_watch=cancel_watch)
        print(f"[Scanner-Video] 🎬 Video scan completed for library_id={library_id}")
        return

    threads_to_use = 1 if is_remote else MAX_SCANNER_THREADS

    if is_remote:
        print(f"[Scanner-VFS] Remote mount path detected. Serializing scan threads({threads_to_use} folders), Skipping heavy archive I/O analysis.")

    # ── [Self-Healing: 사전 DB 무결성 점검 및 손상 감지 시 자동 복구] ──
    try:
        if not database.is_mariadb_mode():
            check_conn = database.get_connection(db_type, wait_timeout=5.0)
            try:
                check_cur = check_conn.cursor()
                res = check_cur.execute("PRAGMA integrity_check;").fetchone()
                if not res or str(res[0]).lower() != 'ok':
                    print(f"[Scanner-SelfHealing] ⚠️ Integrity problem detected ({res}). Running automatic recovery (db_recovery.py).")
                    check_conn.close()
                    _run_db_self_recovery(db_type)
                else:
                    check_conn.close()
            except Exception as db_malformed_err:
                print(f"[Scanner-SelfHealing] ⚠️ DB corruption detected ({db_malformed_err}). Running automatic recovery (db_recovery.py).")
                try:
                    check_conn.close()
                except Exception:
                    pass
                _run_db_self_recovery(db_type)
    except Exception as check_err:
        print(f"[Scanner-SelfHealing] Pre-scan integrity check warning (ignored, continuing): {check_err}")

    result_summary = {}
    conn = database.get_connection(db_type)
    try:
        _scan_library_internal(conn, db_path, library_id, physical_path, force, db_type, target_paths, is_remote, threads_to_use, library_errors, progress_callback=progress_callback, result_summary=result_summary)
    finally:
        try:
            conn.close()
        except Exception:
            pass
        gc.collect()

    _save_report_unless_saved(library_id, library_errors, result_summary, db_type=db_type)
    return result_summary

@scanner_print_control_decorator
def scan_library_path(db_path, library_id, target_path, force=False, skip_vfs_refresh=False):
    """Scan a single book/series subfolder within a library and register just those books
    (used by the 'add one book/series then scan it in' API, as opposed to a full periodic scan)."""
    print(f"🎯 [ScannerEngine] Single-path scan EXECUTING! DB Path={db_path}, Library ID={library_id}, Target='{target_path}', Force={force}")

    library_errors = []
    target_path = str(target_path).strip()
    if not target_path:
        raise ValueError("스캔 경로가 입력되지 않았습니다.")

    db_type = (
        'audiobook' if 'audiobook' in os.path.basename(db_path) else
        'video' if 'video' in os.path.basename(db_path) else
        'adult' if 'adult' in os.path.basename(db_path) else
        'general'
    )

    from utils.drive_helper import is_gdrive_url
    is_gdrive = is_gdrive_url(target_path)
    is_remote = is_remote_path(target_path)

    if not is_gdrive and not os.path.exists(target_path):
        raise FileNotFoundError(f"스캔 대상 경로를 찾을 수 없습니다: {target_path}")

    # 파일 경로를 받으면 os.walk(파일)이 아무것도 내지 않아 처리 없이 성공으로 끝났다 → 그 파일의 폴더를 스캔한다.
    if not is_gdrive and os.path.isfile(target_path):
        print(f"[ScannerEngine] Target is a file; scanning its folder instead: '{target_path}'")
        target_path = os.path.dirname(target_path)

    if not skip_vfs_refresh:
        trigger_vfs_refresh(db_path, library_id, target_path)

    if db_type == 'audiobook':
        print(f"[Scanner-Audiobook] 🎧 Triggering audiobook single-path scan for library_id={library_id}, path='{target_path}'...")
        from services.audiobook_scanner import scan_audiobook_library
        scan_audiobook_library(target_path, library_id=library_id, force=force)
        print(f"[Scanner-Audiobook] 🎧 Audiobook single-path scan completed for library_id={library_id}")
        return

    if db_type == 'video':
        print(f"[Scanner-Video] 🎬 Triggering video single-path scan for library_id={library_id}, path='{target_path}'...")
        from services.video_scanner import scan_video_library
        scan_video_library(target_path, library_id=library_id, force=force)
        print(f"[Scanner-Video] 🎬 Video single-path scan completed for library_id={library_id}")
        return

    threads_to_use = 1 if is_remote else MAX_SCANNER_THREADS

    result_summary = {}
    conn = database.get_connection(db_type)
    try:
        from tools.scanner.path_utils import canonical_path
        _scan_library_internal(
            conn, db_path, library_id, target_path, force, db_type,
            [target_path], is_remote, threads_to_use, library_errors,
            path_scope=canonical_path(target_path), result_summary=result_summary
        )
    finally:
        try:
            conn.close()
        except Exception:
            pass
        gc.collect()

    _save_report_unless_saved(library_id, library_errors, result_summary, db_type=db_type)
    return result_summary


@scanner_print_control_decorator
def scan_library_covers_only(db_path, library_id, physical_path):
    """Force re-extract/regenerate only covers of existing books in library path and sync (skip offset/meta)"""
    print(f"[Scanner-Covers] Cover-only Scan started: Library ID={library_id}, Path='{physical_path}'")
    
    target_paths = [p.strip() for p in str(physical_path).replace('\r', '').split('\n') if p.strip()]
    if not target_paths:
        print(f"[Scanner-Covers] Warning: Scan path does not exist: {physical_path}")
        return

    from utils.scan_cancel import LibraryScanCancelWatch, cover_scan_task_key
    base_name = os.path.basename(str(db_path))
    if 'audiobook' in base_name or 'video' in base_name:
        # Audiobook/video have their own tables and cover caches. This used to fall back to
        # 'general' and rebuild the covers of general category <library_id> instead.
        from services.media_cover_scan_service import scan_media_library_covers
        media_type = 'audiobook' if 'audiobook' in base_name else 'video'
        scan_media_library_covers(media_type, library_id, cancel_watch=LibraryScanCancelWatch(
            media_type, library_id, task_key=cover_scan_task_key(media_type, library_id)))
        return
    db_type = 'adult' if 'adult' in base_name else 'general'
    cancel_watch = LibraryScanCancelWatch(db_type, library_id, task_key=cover_scan_task_key(db_type, library_id))
    conn = database.get_connection(db_type)
    try:
        _scan_library_covers_only_internal(conn, db_path, library_id, physical_path, target_paths, db_type,
                                           cancel_watch=cancel_watch)
    finally:
        try:
            conn.close()
        except Exception:
            pass

def run_sync_scanner():
    """Iterate all databases (general, adult) libraries and execute scan"""
    print("=== File System Sync Scanner Started ===")
    
    from repositories.category_repository import CategoryRepository
    if os.path.exists(DB_GENERAL_PATH):
        libs = CategoryRepository.get_all_libraries('general')
        for lib in libs:
            scan_library(DB_GENERAL_PATH, lib['id'], lib['physical_path'])
            
    if os.path.exists(DB_ADULT_PATH):
        libs = CategoryRepository.get_all_libraries('adult')
        for lib in libs:
            scan_library(DB_ADULT_PATH, lib['id'], lib['physical_path'])

    if os.path.exists(DB_AUDIOBOOK_PATH):
        libs = CategoryRepository.get_all_libraries('audiobook')
        for lib in libs:
            scan_library(DB_AUDIOBOOK_PATH, lib['id'], lib['physical_path'])

    if os.path.exists(DB_VIDEO_PATH):
        libs = CategoryRepository.get_all_libraries('video')
        for lib in libs:
            scan_library(DB_VIDEO_PATH, lib['id'], lib['physical_path'])
