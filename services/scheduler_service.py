# -*- coding: utf-8 -*-
import os
import re
import database
from apscheduler.schedulers.background import BackgroundScheduler
from apscheduler.triggers.cron import CronTrigger
from tools.scanner import scan_library


def _update_task_stage(task_key, stage):
    """DB 큐의 작업 단계(stage) 정보를 갱신합니다."""
    try:
        from repositories.scheduler_repository import SchedulerRepository
        SchedulerRepository.update_task_stage(task_key, stage)
        
        # Redis 캐싱
        try:
            from utils.redis_helper import redis_set
            redis_set(f"status:scan:stage:{task_key}", stage, ex=1800)  # 30분 만료
        except Exception as r_err:
            print(f"[Redis Cache Update Warning] {r_err}")
    except Exception as e:
        print(f"[Scheduler Warning] Failed to update task stage ({task_key} -> {stage}): {e}")


def normalize_cron_expression(cron_expression):
    """Convert Linux-style cron weekday numbers to APScheduler-compatible values.

    Linux cron uses 0-7 where 0 and 7 mean Sunday, 1-6 mean Monday-Saturday.
    APScheduler uses 0-6 where 0 means Monday and 6 means Sunday.
    """
    if not cron_expression:
        return cron_expression

    parts = cron_expression.split()
    if len(parts) != 5:
        return cron_expression

    minute, hour, day, month, day_of_week = parts

    if day_of_week == '*':
        return cron_expression

    if re.fullmatch(r'[A-Za-z]+', day_of_week):
        return cron_expression

    def convert_value(value):
        if value in {'*', '?'}:
            return value
        if value.isdigit():
            number = int(value)
            if number == 0:
                return '6'
            if number == 7:
                return '0'
            if 1 <= number <= 6:
                return str(number - 1)
        return value

    if ',' in day_of_week:
        converted = ','.join(convert_value(v) for v in day_of_week.split(','))
    elif '-' in day_of_week:
        start, end = day_of_week.split('-', 1)
        converted = f"{convert_value(start)}-{convert_value(end)}"
    else:
        converted = convert_value(day_of_week)

    if converted == day_of_week:
        return cron_expression

    return f"{minute} {hour} {day} {month} {converted}"

# 싱글톤 백그라운드 스케줄러 인스턴스 (동적으로 타임존을 재설정하여 가동)
scheduler = BackgroundScheduler()

class SchedulerService:
    @staticmethod
    def stop_scheduler():
        """서버 종료 시 스케줄러 정지 (core.py _graceful_shutdown이 호출).
        실행 중인 작업은 기다리지 않는다 - 종료 중엔 스레드 풀이 이미 닫혀 새 작업 제출도 실패한다."""
        if scheduler.running:
            scheduler.shutdown(wait=False)

    @staticmethod
    def start_scheduler():
        """서버 기동 시 스케줄러를 시작하고 DB에서 기존 스케줄 로드"""
        if not scheduler.running:
            # start() 전에 reload_all_jobs()를 호출하여 configure가 안전하게 실행되도록 조정
            SchedulerService.reload_all_jobs()
            scheduler.start()
            print("[Scheduler] APScheduler started successfully!")
        else:
            SchedulerService.reload_all_jobs()
            
        # ── [Redis 캐시 동기화 백그라운드 Job 등록] ──
        from services.reading_progress_service import (
            ReadingProgressService,
            get_progress_flush_interval_seconds,
        )
        if not scheduler.get_job('redis_cache_flush_job'):
            flush_interval = get_progress_flush_interval_seconds()
            scheduler.add_job(
                ReadingProgressService.flush_progress_cache, 
                'interval', 
                seconds=flush_interval,
                id='redis_cache_flush_job',
                max_instances=1
            )
            print(f"[Scheduler] Redis cache flush job registered successfully (interval: {flush_interval}s)")

        # ── [gdrive 뷰캐시 TTL 정리 백그라운드 Job 등록] ──
        if not scheduler.get_job('gdrive_view_copy_cleanup_job'):
            def _run_gdrive_view_copy_cleanup():
                from services.gdrive_view_copy_service import cleanup_stale_view_copies
                for target_db_type in ['general', 'adult', 'audiobook', 'video']:
                    try:
                        cleanup_stale_view_copies(target_db_type)
                    except Exception as cleanup_err:
                        print(f"[Scheduler ERROR] gdrive view-copy cleanup failed ({target_db_type}): {cleanup_err}")

            scheduler.add_job(
                _run_gdrive_view_copy_cleanup,
                'interval',
                hours=1,
                id='gdrive_view_copy_cleanup_job',
                max_instances=1
            )
            print("[Scheduler] Gdrive view-copy TTL cleanup job registered successfully (interval: 1h)")

        # ── [e-paper 변환본 캐시 정리 (30일·2GB, 설정값)] ──
        if not scheduler.get_job('epaper_cache_cleanup_job'):
            def _run_epaper_cache_cleanup():
                try:
                    from services.epaper_service import cleanup
                    cleanup()
                except Exception as cleanup_err:
                    print(f"[Scheduler ERROR] e-paper cache cleanup failed: {cleanup_err}")

            scheduler.add_job(
                _run_epaper_cache_cleanup,
                'interval',
                hours=6,
                id='epaper_cache_cleanup_job',
                max_instances=1
            )
            print("[Scheduler] e-paper cache cleanup job registered successfully (interval: 6h)")

        # ── [음악 앨범 외부 정보 조회 (album.yaml이 없을 때 플러그인 폴백)] ──
        if not scheduler.get_job('music_lookup_job'):
            def _run_music_lookup():
                from services.music_lookup_service import run_pending
                try:
                    run_pending()
                except Exception as lookup_err:
                    print(f"[Scheduler ERROR] music lookup failed: {lookup_err}")

            scheduler.add_job(
                _run_music_lookup,
                'interval',
                minutes=10,
                id='music_lookup_job',
                max_instances=1
            )
            print("[Scheduler] Music album lookup job registered successfully (interval: 10m)")

        try:
            SchedulerService.auto_resume_interrupted_jobs()
        except Exception as e:
            print(f"[Scheduler ERROR] Auto-resume failed: {e}")

    @staticmethod
    def auto_resume_interrupted_jobs():
        """이전 실행 중 비정상 종료(interrupted)된 카테고리를 찾아 자동으로 재인큐"""
        import database
        from services.scheduler_service import enqueue_scan_job
        from repositories.scheduler_repository import SchedulerRepository
        
        print("[Scheduler] Checking for interrupted scan jobs to auto-resume...")
        for db_type in ['general', 'adult', 'audiobook', 'video']:
            db_path = database.get_db_path(db_type)
            # MariaDB 모드 식별자(mariadb:...)는 파일 경로가 아니므로 파일 존재 검사 스킵
            if not db_path.startswith('mariadb:') and not os.path.exists(db_path):
                continue
                
            try:
                interrupted_libs = SchedulerRepository.get_interrupted_libraries(db_type)
                
                for lib in interrupted_libs:
                    lib_id = lib['id']
                    lib_name = lib['name']
                    phys_path = lib['physical_path']
                    
                    print(f"[Scheduler] 🔄 Auto-resuming interrupted scan: DB={db_type}, Name={lib_name}, ID={lib_id}")
                    
                    # 1. 큐에 적재 전 중복 인큐 방지를 위해 상태를 일단 ready로 업데이트
                    SchedulerRepository.update_library_scan_status(db_type, lib_id, 'ready')
                    
                    # 2. 스캔 큐에 인큐 (Auto-Resume 최우선 재적재)
                    enqueue_scan_job(db_type, db_path, lib_id, phys_path, force=False, force_requeue=True)
                    
            except Exception as e:
                print(f"[Scheduler ERROR] Failed to auto-resume interrupted jobs for {db_type}: {e}")

    @staticmethod
    def reload_all_jobs():
        """모든 DB의 크론 스케줄링 Job 갱신"""
        # DB settings 테이블에서 TIMEZONE 설정을 가져와 스케줄러 타임존 동적 구성
        from services.settings_service import SettingsService
        from zoneinfo import ZoneInfo
        tz_str = SettingsService.get('TIMEZONE', 'UTC')
        
        target_tz = ZoneInfo(tz_str)
        if not scheduler.running:
            try:
                scheduler.configure(timezone=target_tz)
                print(f"[Scheduler] Timezone configured successfully to: {tz_str}")
            except Exception as tz_err:
                print(f"[Scheduler ERROR] Failed to configure scheduler timezone ({tz_str}): {tz_err}")
                try:
                    scheduler.configure(timezone=ZoneInfo('UTC'))
                except:
                    pass
        else:
            try:
                scheduler._timezone = target_tz
                if hasattr(scheduler, 'timezone'):
                    scheduler.timezone = target_tz
                print(f"[Scheduler] Dynamic timezone update (running): {tz_str}")
            except Exception as tz_err:
                print(f"[Scheduler ERROR] Failed to dynamically update running timezone ({tz_str}): {tz_err}")

        # 여기서 다시 만드는 job(카테고리 스캔, lazy 표지 스캔)만 제거한다 - 예전엔 모든 job을 지워 start_scheduler()가
        # 기동 때 한 번만 등록하는 Redis 진행률 flush·gdrive 뷰캐시 정리·음악 정보 조회 job이 카테고리 추가/수정/이동이나
        # 설정 저장 뒤 재시작 전까지 사라졌다(2026-10-21 발견).
        try:
            for job in list(scheduler.get_jobs()):
                if job.id.startswith('scan_') or job.id == 'lazy_scan_covers_job':
                    scheduler.remove_job(job.id)
            print("[Scheduler] All existing scan jobs removed.")
        except Exception as e:
            print(f"[Scheduler] Error removing job: {e}")

        for db_type in ['general', 'adult', 'audiobook', 'video']:
            db_path = database.get_db_path(db_type)
            # MariaDB 모드 식별자(mariadb:...)는 파일 경로가 아니므로 파일 존재 검사 스킵
            if not db_path.startswith('mariadb:') and not os.path.exists(db_path):
                continue
                
            try:
                from repositories.scheduler_repository import SchedulerRepository
                libs = SchedulerRepository.get_scheduled_libraries(db_type)
                
                # general DB에서 LAZY_SCAN_CRON 설정을 가져와 등록
                if db_type == 'general':
                    from repositories.reading_progress_repository import ReadingProgressRepository
                    lazy_cron = ReadingProgressRepository.get_settings_value(db_type, 'LAZY_SCAN_CRON')
                    if lazy_cron:
                        try:
                            lazy_trigger = CronTrigger.from_crontab(lazy_cron)
                            scheduler.add_job(
                                run_lazy_scanner_job,
                                lazy_trigger,
                                id="lazy_scan_covers_job",
                                replace_existing=True
                            )
                            print(f"[Scheduler] Lazy cover scanner job registered: Schedule={lazy_cron}")
                        except ValueError as cron_err:
                            print(f"[Scheduler] Invalid lazy script cron passed ({lazy_cron}): {cron_err}")


                
                for lib in libs:
                    SchedulerService.register_job(db_type, db_path, lib['id'], lib['physical_path'], lib['cron_schedule'])
            except Exception as e:
                print(f"[Scheduler] {db_type} Error loading library: {e}")

    @staticmethod
    def register_job(db_type, db_path, library_id, physical_path, cron_expression):
        """특정 라이브러리의 스케줄러 Job 등록"""
        job_id = f"scan_{db_type}_{library_id}"
        
        normalized_expression = normalize_cron_expression(cron_expression)

        # 크론 검증
        try:
            trigger = CronTrigger.from_crontab(normalized_expression)
        except ValueError as e:
            print(f"[Scheduler] Invalid cron expression passed ({cron_expression}): {e}")
            return False

        # 기존 같은 ID의 job이 있으면 제거
        try:
            if scheduler.get_job(job_id):
                scheduler.remove_job(job_id)
        except Exception:
            pass

        from services.scheduler_service import enqueue_scan_job
        scheduler.add_job(
            enqueue_scan_job,
            trigger,
            id=job_id,
            args=[db_type, db_path, library_id, physical_path],
            replace_existing=True
        )
        print(f"[Scheduler] Job registered: ID={job_id}, Schedule={cron_expression} (normalized={normalized_expression})")
        return True

    @staticmethod
    def remove_job(db_type, library_id):
        """특정 라이브러리 Job 제거"""
        job_id = f"scan_{db_type}_{library_id}"
        try:
            if scheduler.get_job(job_id):
                scheduler.remove_job(job_id)
                print(f"[Scheduler] Job removed: ID={job_id}")
        except Exception as e:
            print(f"[Scheduler] Job removal failed: ID={job_id}, Error: {e}")


def run_scan_job(db_type, db_path, library_id, physical_path, force=False, initial_add_scan=False, trigger_type='manual', is_cron=False, **kwargs):
    """실제 스케줄에 맞춰 구동될 래핑 헬퍼 함수 (진행 및 내역 상세 로깅 보강)"""
    import database
    from tools.scanner import scan_library
    from datetime import datetime
    
    # [버그조치] 큐 대기 시간 중 카테고리 경로 수정 시의 일관성 보장을 위해 DB 최신 경로 실시간 갱신
    try:
        from repositories.scheduler_repository import SchedulerRepository
        latest_path = SchedulerRepository.get_library_physical_path(db_type, library_id)
        if latest_path:
            physical_path = latest_path
    except Exception as e_path:
        print(f"[Scanner-Trigger WARNING] Failed to query latest physical_path from DB: {e_path}")

    from utils.time_helper import scan_elapsed
    from utils.scan_log_helper import write_scan_log

    start_time = datetime.now()

    # DB가 현재 최적화(VACUUM 등) 튜닝 진행 중인 경우, 완료될 때까지 안전하게 대기
    from services.db_tuning_service import is_db_tuning
    import time
    from utils.library_scan_progress import ThrottledStageReporter

    # 스캔 활동창에 "폴더 탐색 중 · N개 방문" → "도서 파일 done/total (P%)"를 2초 간격으로 보여준다.
    scan_task_key = f'library_scan_{db_type}_{library_id}'
    scan_progress_reporter = ThrottledStageReporter(lambda text: _update_task_stage(scan_task_key, text))

    def is_connection_refused_error(err):
        reason = getattr(err, 'reason', err)
        if isinstance(reason, ConnectionRefusedError):
            return True
        errno = getattr(reason, 'errno', None)
        if errno in (111, 10061):
            return True
        return 'Connection refused' in str(reason)

    def is_transient_scan_error(err):
        text = str(err).lower()
        transient_markers = (
            'persistent db contention',
            'database is locked',
            'database table is locked',
            'database schema is locked',
        )
        if any(marker in text for marker in transient_markers):
            return True
        # MariaDB lock-wait-timeout(1205)/deadlock(1213)도 일시적 경합으로 보고 스캔을 재시도한다.
        from utils.db_retry import is_db_locked_error
        return is_db_locked_error(err)

    def is_vfs_refresh_success_response(res_text, rel_path):
        text = str(res_text or '').strip()
        lowered = text.lower()
        if not text:
            return False, 'empty response'
        if 'file does not exist' in lowered:
            return False, 'file does not exist'

        try:
            payload = json.loads(text)
        except Exception:
            return True, 'non-json success response'

        if isinstance(payload, dict) and payload.get('error'):
            return False, str(payload.get('error'))

        result = payload.get('result') if isinstance(payload, dict) else None
        if isinstance(result, dict):
            entry = result.get(rel_path)
            if isinstance(entry, str) and 'file does not exist' in entry.lower():
                return False, entry
            # Any explicit entry for the requested path that is not an error string is acceptable.
            if rel_path in result:
                return True, str(entry)

        return True, 'ok'
    
    wait_count = 0
    while is_db_tuning(db_type):
        print(f"[Scanner-Trigger] ⚠️ DB Tuning ({db_type}) in progress. Waiting 3 seconds... (elapsed: {wait_count * 3}s)")
        write_scan_log("⚠️ A database optimization (tuning) job is running. Waiting until it finishes.")
        time.sleep(10.0)
        wait_count += 1
        if wait_count > 40:  # 최대 2분 대기
            print(f"[Scanner-Trigger WARNING] DB Tuning wait timeout. Proceeding with scan anyway.")
            write_scan_log("⚠️ Tuning wait timed out; starting the scan anyway.")
            break

    print(f"[Scanner-Trigger] 🚀 Immediate scan started: DB={db_type}, ID={library_id}, Path={physical_path}, Force={force}")
    write_scan_log(f"Scan starting - DB={db_type}, LibraryID={library_id}, Path='{physical_path}', Force={force}")

    # VFS 갱신 단계도 사용자 관점에서는 스캔 진행 중이므로 즉시 scanning 상태로 전환
    try:
        from repositories.scheduler_repository import SchedulerRepository
        SchedulerRepository.update_library_scan_status(db_type, library_id, 'scanning')
    except Exception as e:
        print(f"[Scheduler] Scan state update error(before VFS): {e}")
    
    # 큐 세부 진행 단계를 VFS 갱신 중으로 기록
    _update_task_stage(f"library_scan_{db_type}_{library_id}", 'vfs_refresh')

    # 사용자 중단 요청 감시 (VFS 단계와 스캔 시작 전). 스캔 본체는 엔진이 같은 방식으로 본다.
    from utils.scan_cancel import LibraryScanCancelWatch, ScanCancelledError, reset_scan_status_after_cancel
    cancel_watch = LibraryScanCancelWatch(db_type, library_id)
    
    # VFS 캐시 사전 갱신 옵션 확인 및 수행
    vfs_refreshed_in_wrapper = False
    try:
        from repositories.scheduler_repository import SchedulerRepository
        row_chk = SchedulerRepository.get_library_vfs_config(db_type, library_id)
        
        # 원격 경로가 있는지 확인 (rclone VFS 마운트 경로 전용, 구글 드라이브 웹 링크 제외)
        from utils.drive_helper import is_remote_path, is_gdrive_url, is_rclone_vfs_path
        target_paths_raw = [p.strip() for p in str(physical_path).replace('\r', '').split('\n') if p.strip()]
        target_paths = list(dict.fromkeys(target_paths_raw))
        has_remote_paths = any(is_remote_path(p) and not is_gdrive_url(p) for p in target_paths)
        has_rclone_vfs_paths = any(is_rclone_vfs_path(p) for p in target_paths)
        
        library_is_remote = bool(row_chk and row_chk.get('is_remote') == 1)

        # 원격 드라이브로 명시된 라이브러리에서만 VFS 갱신을 허용한다.
        # 체크 해제(is_remote=0) 시에는 경로 판별 결과와 무관하게 RC 통신을 시도하지 않는다.
        should_vfs_refresh = library_is_remote and ((row_chk and row_chk['vfs_refresh_before_scan'] == 1) or has_rclone_vfs_paths)
        vfs_flag_enabled = bool(row_chk and row_chk['vfs_refresh_before_scan'] == 1)
        print(
            f"[Scanner-Trigger] VFS decision: remote_flag={library_is_remote}, flag_enabled={vfs_flag_enabled}, "
            f"has_remote_paths={has_remote_paths}, has_rclone_vfs_paths={has_rclone_vfs_paths}, effective_refresh={should_vfs_refresh}, "
            f"target_paths={target_paths}"
        )
        write_scan_log(
            f"VFS decision: remote_flag={library_is_remote}, flag_enabled={vfs_flag_enabled}, has_remote_paths={has_remote_paths}, has_rclone_vfs_paths={has_rclone_vfs_paths}, "
            f"effective_refresh={should_vfs_refresh}, target_paths={target_paths}"
        )
        
        if should_vfs_refresh:
            vfs_refreshed_in_wrapper = True
            if has_rclone_vfs_paths and not (row_chk and row_chk['vfs_refresh_before_scan'] == 1):
                print(f"[Scanner-Trigger] ⚠️ Remote paths detected while VFS flag is disabled. Forcing VFS refresh for data integrity.")
                write_scan_log("⚠️ Remote path detected. Forcing a VFS refresh (for data integrity).")
            else:
                print(f"[Scanner-Trigger] VFS pre-refresh active. Attempting rclone cache update.")
                write_scan_log("Trying VFS pre-refresh (rclone API)")
            
            import urllib.request
            import urllib.parse
            import json
            import base64
            
            # RC URL 조회: 라이브러리별 rclone_rc_url 우선 → 전역 RCLONE_RC_URL 폴백 (vfs.py와 동일)
            rc_urls = []
            rc_url_source = None
            try:
                row_lib = row_chk

                if row_lib and row_lib['rclone_rc_url'] and row_lib['rclone_rc_url'].strip():
                    # 라이브러리별 RC URL 우선 사용
                    rc_urls = [u.strip().rstrip('/') for u in str(row_lib['rclone_rc_url']).split(',') if u.strip()]
                    rc_url_source = 'library'
                else:
                    # 전역 설정 폴백
                    try:
                        from repositories.reading_progress_repository import ReadingProgressRepository
                        val_g = ReadingProgressRepository.get_settings_value(db_type, 'RCLONE_RC_URL')
                        if val_g:
                            rc_urls = [u.strip().rstrip('/') for u in str(val_g).split(',') if u.strip()]
                            rc_url_source = 'global'
                    except Exception:
                        pass
            except Exception:
                pass

            if not rc_urls:
                if initial_add_scan:
                    print(f"[Scanner-Trigger] Initial add scan has no configured RC URL. Skipping VFS refresh for library {library_id}.")
                    write_scan_log("Initial automatic scan: no Rclone RC URL is set, skipping the VFS pre-refresh.")
                    vfs_refreshed_in_wrapper = False
                else:
                    rc_urls = ["http://localhost:5572", "http://host.docker.internal:5572"]
                    rc_url_source = 'default'

            # 중복 RC URL 제거 (순서 보존)
            rc_urls = list(dict.fromkeys(rc_urls))
            
            try:
                from utils.drive_helper import get_rclone_refresh_dirs
                
                remote_paths = list(dict.fromkeys([p for p in target_paths if is_rclone_vfs_path(p)]))
                if not remote_paths:
                    print("[Scanner-Trigger] VFS refresh skipped: no rclone VFS paths resolved by detector. (likely SMB/NFS or forced setting only)")
                    write_scan_log("VFS refresh skipped: no targets were identified as rclone VFS paths. (May be SMB/NFS or a forced-refresh setting)")
                
                for r_path in remote_paths:
                    if not rc_urls:
                        break

                    # 중간에 스캔 취소가 요청되었는지 확인 - 감지하면 아래 스캔 시작 전 확인에서 끝낸다.
                    if cancel_watch.requested():
                        print(f"[Scanner-Trigger] Scan cancellation detected during VFS refresh loop. Aborting VFS updates.")
                        write_scan_log("Scan cancel detected. Stopping the VFS refresh.")
                        break

                    rel_paths = get_rclone_refresh_dirs(r_path)
                    print(f"[Scanner-Trigger] VFS cache update target folder candidates: {rel_paths}")
                    
                    refreshed = False
                    for rel_idx, rel_path in enumerate(rel_paths, start=1):
                        print(f"[Scanner-Trigger] VFS refresh candidate path attempt: '{rel_path}' ({rel_idx}/{len(rel_paths)})")
                        write_scan_log(f"Trying VFS refresh candidate path: {rel_path} ({rel_idx}/{len(rel_paths)})")
                        for rc_url in rc_urls:
                            try:
                                parsed = urllib.parse.urlparse(rc_url)
                                headers = {'Content-Type': 'application/json'}
                                
                                # URL 내 인증 정보(user:pass@host) 파싱 및 Basic Auth 헤더 적용 (vfs.py와 동일)
                                if parsed.username and parsed.password:
                                    auth_str = f"{parsed.username}:{parsed.password}"
                                    auth_b64 = base64.b64encode(auth_str.encode('utf-8')).decode('utf-8')
                                    headers['Authorization'] = f"Basic {auth_b64}"
                                    
                                    # URL에서 인증 정보를 제거한 클린 URL 생성
                                    netloc = parsed.netloc.split('@')[-1]
                                    clean_rc_url = f"{parsed.scheme}://{netloc}"
                                else:
                                    clean_rc_url = rc_url
                                
                                full_url = f"{clean_rc_url.rstrip('/')}/vfs/refresh"
                                req_data = json.dumps({"dir": rel_path, "recursive": "true"}).encode('utf-8')
                                req = urllib.request.Request(
                                    full_url, 
                                    data=req_data,
                                    headers=headers
                                )
                                for attempt in range(1, 4):
                                    try:
                                        with urllib.request.urlopen(req, timeout=1200) as resp:
                                            res_text = resp.read().decode('utf-8')
                                            ok, reason = is_vfs_refresh_success_response(res_text, rel_path)
                                            if ok:
                                                print(f"[Scanner-Trigger] VFS update result (server={clean_rc_url}, path={rel_path}): {res_text}")
                                                print(f"[Scanner-Trigger] VFS refresh candidate selected: '{rel_path}' ({rel_idx}/{len(rel_paths)})")
                                                write_scan_log(f"VFS refresh done (server={clean_rc_url}, path={rel_path}): {res_text}")
                                                write_scan_log(f"VFS refresh succeeded for candidate path: {rel_path} ({rel_idx}/{len(rel_paths)})")
                                                refreshed = True
                                                break
                                            print(f"[Scanner-Trigger WARNING] VFS update returned non-success payload (server={clean_rc_url}, path={rel_path}): {reason}")
                                            write_scan_log(f"VFS update request failed ({rel_path}): non-success response - {reason}")
                                            break
                                    except urllib.error.HTTPError as http_ex:
                                        err_body = http_ex.read().decode('utf-8') if hasattr(http_ex, 'read') else str(http_ex)
                                        print(f"[Scanner-Trigger ERROR] VFS update request failed ({rel_path}): {http_ex.code} - {err_body}")
                                        write_scan_log(f"VFS update request failed ({rel_path}): {http_ex.code} - {err_body}")
                                        break
                                    except urllib.error.URLError as http_ex:
                                        if attempt < 3 and is_connection_refused_error(http_ex):
                                            print(f"[Scanner-Trigger WARNING] VFS RC server not ready yet (source={rc_url_source}, server={clean_rc_url}, path={rel_path}, attempt={attempt}/3). Retrying shortly.")
                                            write_scan_log(f"VFS RC server refused the connection, retrying (server={clean_rc_url}, path={rel_path}, attempt={attempt}/3)")
                                            time.sleep(2.0)
                                            continue
                                        # 로그에 인증 정보 노출 방지
                                        safe_url = rc_url
                                        if '@' in rc_url:
                                            try:
                                                p = urllib.parse.urlparse(rc_url)
                                                safe_url = f"{p.scheme}://****:****@{p.netloc.split('@')[-1]}"
                                            except Exception:
                                                safe_url = "[Protected URL]"
                                        print(f"[Scanner-Trigger ERROR] VFS update request failed ({rel_path}): Server='{safe_url}', Error={http_ex}")
                                        write_scan_log(f"VFS update request failed ({rel_path}): {http_ex}")
                                        break
                                    except Exception as http_ex:
                                        # 로그에 인증 정보 노출 방지
                                        safe_url = rc_url
                                        if '@' in rc_url:
                                            try:
                                                p = urllib.parse.urlparse(rc_url)
                                                safe_url = f"{p.scheme}://****:****@{p.netloc.split('@')[-1]}"
                                            except Exception:
                                                safe_url = "[Protected URL]"
                                        print(f"[Scanner-Trigger ERROR] VFS update request failed ({rel_path}): Server='{safe_url}', Error={http_ex}")
                                        write_scan_log(f"VFS update request failed ({rel_path}): {http_ex}")
                                        break

                                if refreshed:
                                    break
                            except Exception as e_rc:
                                print(f"[Scanner-Trigger ERROR] VFS RC URL processing error: {e_rc}")
                                write_scan_log(f"VFS RC URL handling error: {e_rc}")

                        if refreshed:
                            break

                    if refreshed:
                        continue
            except Exception as e_vfs:
                print(f"[Scanner-Trigger ERROR] Error during VFS refresh: {e_vfs}")
                write_scan_log(f"VFS refresh error: {e_vfs}")
        else:
            if not library_is_remote:
                print("[Scanner-Trigger] VFS refresh skipped: remote drive flag is disabled.")
                write_scan_log("VFS refresh skipped: the remote drive setting is off.")
            else:
                print("[Scanner-Trigger] VFS refresh skipped: disabled and no rclone VFS paths detected.")
                write_scan_log("VFS refresh skipped: it is off and no rclone VFS path was detected.")
    except Exception as db_err:
        print(f"[Scanner-Trigger] Error reading VFS options from DB: {db_err}")
    
    # 내부 enum('book_scan') 대신 사용자에게 의미 있는 현재 단계를 먼저 표시한다.
    scan_progress_reporter('discover', count=0)

    try:
        # 로컬(비원격) 경로는 스캔이 매우 빠르게 끝나 flush 타이밍 경합이 발생하기 쉬워
        # 재시도 횟수/간격을 조금 더 보수적으로 운용한다.
        # 고정 정책: 최대 5회 재시도(총 6회 시도), 6회차부터 상세 경합 로그 출력
        max_scan_attempts = 6
        if vfs_refreshed_in_wrapper:
            retry_wait_seconds = (1.5, 2.0, 3.0, 5.0, 8.0)
            retry_policy_label = 'vfs'
        else:
            retry_wait_seconds = (2.0, 4.0, 6.0, 8.0, 10.0)
            retry_policy_label = 'local'

        print(
            f"[Scanner-Trigger] Retry policy selected: mode={retry_policy_label}, "
            f"attempts={max_scan_attempts}, waits={retry_wait_seconds}"
        )
        write_scan_log(
            f"Retry policy: mode={retry_policy_label}, attempts={max_scan_attempts}, waits={retry_wait_seconds}"
        )

        # VFS 갱신 중이나 그 전(DB 튜닝 대기)에 들어온 중단 요청은 여기서 처리한다.
        if cancel_watch.requested():
            raise ScanCancelledError("사용자 요청으로 스캔이 중지되었습니다 (before scan).", data_changed=False)

        for attempt in range(1, max_scan_attempts + 1):
            try:
                # 재시도는 스캔을 처음부터 다시 시작하므로 이전 시도의 진행 표시 상태를 비운다.
                scan_progress_reporter.reset()
                result_summary = scan_library(
                    db_path, library_id, physical_path, force=force,
                    skip_vfs_refresh=vfs_refreshed_in_wrapper,
                    progress_callback=scan_progress_reporter,
                )
                break
            except Exception as scan_err:
                if attempt < max_scan_attempts and is_transient_scan_error(scan_err):
                    wait_sec = retry_wait_seconds[min(attempt - 1, len(retry_wait_seconds) - 1)]
                    next_attempt = attempt + 1
                    if next_attempt >= 6:
                        print(
                            f"[Scanner-Trigger WARNING] Transient scan error persists "
                            f"(attempt {attempt}/{max_scan_attempts}): {scan_err}. "
                            f"Entering attempt {next_attempt} after {wait_sec:.1f}s."
                        )
                        write_scan_log(
                            f"Transient DB contention error persists (attempt {attempt}/{max_scan_attempts}): {scan_err}. "
                            f"Trying attempt {next_attempt} in {wait_sec:.1f}s."
                        )
                    time.sleep(wait_sec)
                    continue
                raise
        
        # 2. 성공 시 'ready' 및 last_scanned_at 기록
        duration, end_str = scan_elapsed(start_time)

        from repositories.scheduler_repository import SchedulerRepository
        try:
            SchedulerRepository.update_library_scan_success(db_type, library_id, end_str)
        except Exception as repo_err:
            print(f"[Scanner-Trigger WARNING] Secondary status update skipped (already committed atomically in engine): {repo_err}")
        
        msg = f"Scan completed - DB={db_type}, LibraryID={library_id}, elapsed={duration:.2f}s"
        print(f"[Scanner-Trigger] ✅ {msg}")
        write_scan_log(msg)
        # 알림센터 "최근 완료"용 결과 요약 (새 도서 수/에러 수) - 큐 워커가 scan_history에 남긴다.
        return result_summary
    except ScanCancelledError as cancel_err:
        # 중단은 실패가 아니다: 상태를 ready로 돌리고(last_scanned_at은 그대로) 큐 워커가 cancelled로 기록하게 올린다.
        duration, _ = scan_elapsed(start_time)
        try:
            reset_scan_status_after_cancel(db_type, library_id)
        except Exception as reset_err:
            print(f"[Scanner-Trigger WARNING] Scan status reset after cancel failed: {reset_err}")
        msg = f"Scan cancelled - DB={db_type}, LibraryID={library_id}, elapsed={duration:.2f}s ({cancel_err})"
        print(f"[Scanner-Trigger] 🛑 {msg}")
        write_scan_log(msg)
        raise
    except Exception as e:
        # 3. 실패 시 'failed' 기록
        duration, _ = scan_elapsed(start_time)
        try:
            from repositories.scheduler_repository import SchedulerRepository
            SchedulerRepository.update_library_scan_status(db_type, library_id, 'failed')
        except Exception:
            pass
        
        msg = f"Scan failed - DB={db_type}, LibraryID={library_id}, elapsed={duration:.2f}s, error={e}"
        print(f"[Scanner-Trigger] ❌ {msg}")
        write_scan_log(msg)
        raise


def enqueue_scan_job(db_type, db_path, library_id, physical_path, force=False, force_requeue=False, trigger_type='cron'):
    from services.scanner_queue import scanner_queue
    scanner_queue.enqueue(
        'library_scan',
        db_type=db_type,
        db_path=db_path,
        library_id=library_id,
        physical_path=physical_path,
        force=force,
        force_requeue=force_requeue,
        trigger_type=trigger_type,
        is_cron=(trigger_type == 'cron')
    )

def run_lazy_scanner_job():
    """백그라운드 스캐너 작업을 큐에 적재"""
    from services.scanner_queue import scanner_queue
    print("[Scheduler] Lazy cover scanner job scheduled -> Enqueuing if no Lazy-Scanner is active...")
    scanner_queue.enqueue('lazy_scan', trigger_type='lazy')



