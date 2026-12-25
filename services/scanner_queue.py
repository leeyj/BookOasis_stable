# -*- coding: utf-8 -*-
import os
import sys
import json
import hashlib
import time
import subprocess
import datetime
import database

# SIGTERM/SIGINT 수신 시 워커 루프를 안전 종료하기 위한 전역 플래그
stop_requested = False


def _is_recent_scan_finished_at(value, now=None, max_age_seconds=20):
    """작업 종료 시각이 활동창에 남길 짧은 표시 구간 안인지 판정한다."""
    if isinstance(value, str):
        raw = value.strip()
        if raw.endswith('Z'):
            raw = raw[:-1] + '+00:00'
        try:
            value = datetime.datetime.fromisoformat(raw)
        except (TypeError, ValueError):
            return False
    if not isinstance(value, datetime.datetime):
        return False

    if now is None:
        now = datetime.datetime.now(value.tzinfo)
    elif value.tzinfo and now.tzinfo is None:
        now = now.replace(tzinfo=value.tzinfo)
    elif not value.tzinfo and now.tzinfo:
        now = now.replace(tzinfo=None)

    age_seconds = (now - value).total_seconds()
    return -2 <= age_seconds <= max_age_seconds


def _is_library_pending_delete(kwargs):
    """스캔 대상 카테고리가 삭제 대기(pending_delete) 중이거나 이미 없으면 True - 지워지는 카테고리에 도서를 다시 넣지 않는다."""
    try:
        from repositories.category_repository import CategoryRepository
        lib = CategoryRepository.get_library_by_id(kwargs.get('db_type', 'general'), int(kwargs.get('library_id')))
    except Exception:
        return False
    return not lib or bool(int(lib.get('pending_delete') or 0))


# 엔진/스캔 래퍼도 던지므로 가벼운 공용 모듈에 둔다. 기존 import 경로(services.scanner_queue)는 유지.
from utils.scan_cancel import ScanCancelledError  # noqa: E402,F401

class ScannerQueue:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super(ScannerQueue, cls).__new__(cls)
        return cls._instance

    def log(self, message):
        try:
            from utils.logger import print_msg
            print_msg(f"[Queue] {message}")
        except:
            print(f"[Queue] {message}")

    def _invalidate_status_cache(self):
        self._cached_status = None
        self._cached_status_time = 0.0

    def _get_task_key(self, task_type, kwargs):
        if task_type == 'lazy_scan':
            return 'lazy_scan'
        elif task_type in ('library_scan', 'cover_scan', 'library_delete', 'library_transfer'):
            db_type = kwargs.get('db_type', 'general')
            library_id = kwargs.get('library_id')
            return f"{task_type}_{db_type}_{library_id}"
        elif task_type == 'batch_book_scan':
            db_type = kwargs.get('db_type', 'general')
            book_ids = kwargs.get('book_ids') or []
            normalized_ids = ','.join(sorted(str(book_id) for book_id in book_ids))
            target_hash = hashlib.sha256(normalized_ids.encode('utf-8')).hexdigest()[:16]
            return f"batch_book_scan_{db_type}_{target_hash}"
        elif task_type == 'gdrive_copy':
            db_type = kwargs.get('db_type', 'general')
            dest_local_path = str(kwargs.get('dest_local_path') or '').strip().rstrip('/\\')
            return f"gdrive_copy_{db_type}_{dest_local_path}"
        return str(task_type)

    def enqueue(self, task_type, **kwargs):
        task_key = self._get_task_key(task_type, kwargs)
        force_requeue = kwargs.pop('force_requeue', False)
        # 워커 프로세스 자신이 등록할 때는 core(웹 앱)를 불러와 워커 생존을 확인할 필요가 없다.
        ensure_worker = kwargs.pop('ensure_worker', True)
        if task_type in ('library_scan', 'cover_scan') and _is_library_pending_delete(kwargs):
            self.log(f"Task '{task_key}' rejected: the category is being deleted.")
            return False
        try:
            from repositories.scanner_queue_repository import ScannerQueueRepository
            existing = ScannerQueueRepository.get_task_by_key(task_key)
            if existing and existing['status'] in ('pending', 'running', 'exit_pending') and not force_requeue:
                self.log(f"Task '{task_key}' is already in state '{existing['status']}'. Rejecting duplicate.")
                return False

            kwargs_json = json.dumps(kwargs, ensure_ascii=False)
            now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

            success = False
            if existing:
                success = ScannerQueueRepository.update_task_to_pending(
                    existing['id'], task_type, kwargs_json, now_str, force_requeue=force_requeue
                )
                if not success:
                    # [버그픽스] update_task_to_pending()이 False를 반환한 경우:
                    # existing row가 pending/running 상태여서 WHERE 조건이 불충족된 것.
                    # (get_task_by_key 조회 후 status가 바뀐 race condition 또는 exit_pending 등 예외 상태)
                    # → 새 row를 INSERT하여 확실히 대기열에 추가한다.
                    self.log(
                        f"Task '{task_key}': update_task_to_pending failed (row id={existing['id']}, "
                        f"status={existing['status']}). Falling back to INSERT new row."
                    )
                    try:
                        success = ScannerQueueRepository.insert_task(task_type, task_key, kwargs_json, now_str)
                    except Exception as insert_err:
                        # INSERT도 실패한 경우: 이미 pending/running인 동일 키 row가 있다는 의미이므로 중복 거부
                        self.log(
                            f"Task '{task_key}': INSERT fallback also failed ({insert_err}). "
                            f"Treating as already queued."
                        )
                        return False
            else:
                success = ScannerQueueRepository.insert_task(task_type, task_key, kwargs_json, now_str)

            if not success:
                self.log(
                    f"Task '{task_key}' was not enqueued because it is already pending/running "
                    f"(or no DB row was written)."
                )
                return False

            self._invalidate_status_cache()
            self.log(f"Task '{task_key}' enqueued successfully (DB-backed).")

            # 내장 워커 가동 상태 헬스체크 및 필요 시 자동 재기동
            if ensure_worker:
                try:
                    from core import ensure_scanner_worker_running
                    ensure_scanner_worker_running()
                except Exception as w_err:
                    pass

            # Redis List에 작업 키 푸시
            try:
                from utils.redis_helper import redis_lpush
                redis_lpush("queue:scanner", task_key)
            except Exception as r_err:
                self.log(f"Redis queue push failed (ignored): {r_err}")

            return True
        except Exception as e:
            self.log(f"Enqueue failed: {e}")
            return False


    def add_task(self, task_type, **kwargs):
        """webhook 등에서 호출하는 하위 호환성용 메서드"""
        return self.enqueue(task_type, **kwargs)

    def get_queue_status(self):
        """현재 실행 중인 작업과 큐 대기열의 상태를 반환합니다 (DB Lock 지연 방지 메모리 캐시 포함)."""
        import time
        now = time.time()
        if hasattr(self, '_cached_status') and hasattr(self, '_cached_status_time'):
            if now - self._cached_status_time < 0.5:
                return self._cached_status

        status = {
            'running': None,
            'pending': [],
            'recent_book_scans': [],
        }
        try:
            from repositories.scanner_queue_repository import ScannerQueueRepository
            row_run, rows_pending = ScannerQueueRepository.fetch_queue_status()
            recent_rows = ScannerQueueRepository.fetch_recent_batch_book_scans()
            
            if row_run:
                try:
                    kwargs = json.loads(row_run['kwargs']) if row_run['kwargs'] else {}
                except:
                    kwargs = {}
                status['running'] = {
                    'type': row_run['task_type'],
                    'key': row_run['task_key'],
                    'kwargs': kwargs,
                    'enqueued_at': row_run['enqueue_at'],
                    'started_at': row_run['started_at'],
                    'stage': row_run['stage']
                }

            for row in rows_pending:
                try:
                    kwargs = json.loads(row['kwargs']) if row['kwargs'] else {}
                except:
                    kwargs = {}
                status['pending'].append({
                    'type': row['task_type'],
                    'key': row['task_key'],
                    'kwargs': kwargs,
                    'enqueued_at': row['enqueue_at'],
                    'stage': row['stage']
                })

            for row in recent_rows:
                if not _is_recent_scan_finished_at(row.get('finished_at')):
                    continue
                try:
                    kwargs = json.loads(row['kwargs']) if row.get('kwargs') else {}
                except (TypeError, ValueError, json.JSONDecodeError):
                    kwargs = {}
                status['recent_book_scans'].append({
                    'id': row['id'],
                    'type': row['task_type'],
                    'key': row['task_key'],
                    'kwargs': kwargs,
                    'enqueued_at': row['enqueue_at'],
                    'started_at': row['started_at'],
                    'finished_at': row['finished_at'],
                    'stage': row.get('stage'),
                    'status': row['status'],
                })
        except Exception as e:
            self.log(f"Failed to get queue status from DB: {e}")

        self._cached_status = status
        self._cached_status_time = now
        return status


    def clear_queue(self):
        """대기열에 있는 모든 작업을 취소(cancelled) 처리합니다."""
        try:
            from repositories.scanner_queue_repository import ScannerQueueRepository
            now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            count = ScannerQueueRepository.clear_pending_tasks(now_str)
            if count:
                self._invalidate_status_cache()
                try:
                    from utils.redis_helper import redis_del
                    redis_del("queue:scanner")
                except Exception as redis_error:
                    self.log(f"Redis queue clear failed (ignored): {redis_error}")
            self.log(f"Queue cleared. Cancelled {count} pending items in DB.")
            return count
        except Exception as e:
            self.log(f"Failed to clear queue: {e}")
            return 0

    def cancel_pending_task(self, task_key):
        """대기열에 있는 특정 작업 1건을 취소(cancelled) 처리합니다."""
        if not task_key:
            return False
        try:
            from repositories.scanner_queue_repository import ScannerQueueRepository
            now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            success = ScannerQueueRepository.cancel_task(task_key, now_str)
            if success:
                self._invalidate_status_cache()
                try:
                    from utils.redis_helper import redis_lrem
                    redis_lrem("queue:scanner", task_key)
                except Exception as redis_error:
                    self.log(f"Redis pending task removal failed (ignored): {redis_error}")
                self.log(f"Pending task '{task_key}' cancelled successfully in DB.")
            return success
        except Exception as e:
            self.log(f"Failed to cancel pending task: {e}")
            return False

    def cancel_running_task(self, task_key):
        """실행 중인 특정 작업(현재는 lazy_scan만 지원)에 취소 요청 플래그를 설정합니다.
        워커 프로세스가 폴링 중 이를 감지하여 subprocess를 강제 종료하고 안전 중단합니다."""
        if not task_key:
            return False
        try:
            from repositories.scanner_queue_repository import ScannerQueueRepository
            success = ScannerQueueRepository.request_cancel_running_task(task_key)
            if success:
                self._invalidate_status_cache()
                self.log(f"Cancel flag set for running task '{task_key}'. Worker will stop it shortly.")
            return success
        except Exception as e:
            self.log(f"Failed to request cancel for running task: {e}")
            return False


def run_scanner_worker_loop():
    """
    독립된 백그라운드 프로세스에서 동작할 워커의 무한루프 진입점입니다.
    """
    try:
        from utils.logger import setup_rotating_logger
        setup_rotating_logger()
    except:
        pass

    sq = ScannerQueue()
    sq.log(f"Scanner worker process started. PID: {os.getpid()}")

    from repositories.scanner_queue_repository import ScannerQueueRepository

    # 부팅 시 이전 실행 중 고착(stale/hung)된 running/exit_pending 태스크 자동 정화 (OS 프로세스 생존 검사)
    try:
        cleaned_count = ScannerQueueRepository.cleanup_stale_tasks()
        if cleaned_count > 0:
            sq.log(f"Cleaned up {cleaned_count} stale/hung running tasks from queue.")
    except Exception as c_err:
        sq.log(f"Stale task cleanup warning: {c_err}")

    _requeue_pending_library_deletes(sq)

    last_stale_check = time.time()
    global stop_requested

    while True:
        if stop_requested:
            sq.log("Shutdown flag detected. Exiting scanner worker loop.")
            break

        # 5분 간격 주기적 고착 작업 자동 정화 (OS 프로세스 소멸 검사)
        now_ts = time.time()
        if now_ts - last_stale_check > 300:
            try:
                ScannerQueueRepository.cleanup_stale_tasks()
            except Exception:
                pass
            last_stale_check = now_ts

        try:
            # Redis가 사용 가능한 경우 BRPOP으로 작업 대기
            task_key_popped = None
            try:
                from utils.redis_helper import redis_brpop
                task_key_popped = redis_brpop("queue:scanner", timeout=3)
            except Exception as r_pop_err:
                pass

            task = None
            if task_key_popped:
                task = ScannerQueueRepository.get_pending_task_by_key(task_key_popped)

            # Fallback
            if not task:
                task = ScannerQueueRepository.get_next_pending_task()
            
            if not task:
                from utils.redis_helper import get_redis_client
                if not get_redis_client():
                    time.sleep(3.0)
                else:
                    time.sleep(0.5)
                continue

            if stop_requested:
                sq.log("Shutdown flag detected before task acquisition. Exiting scanner worker loop.")
                break

                
            task_id = task['id']
            task_type = task['task_type']
            task_key = task['task_key']
            
            try:
                kwargs = json.loads(task['kwargs']) if task['kwargs'] else {}
            except Exception as j_err:
                kwargs = {}
                sq.log(f"Failed to parse kwargs JSON: {j_err}")

            # 2. Race Condition 방지를 위한 원자적 상태 변경 시도
            now_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            success = ScannerQueueRepository.try_acquire_task(task_id, now_str)
            if not success:
                sq.log(f"Task acquire skipped: key={task_key}, id={task_id}, reason=already acquired by another worker")
                continue
                
            sq.log(f"🚀 [Worker-Acquire] Task STARTED: key={task_key}, type={task_type}, id={task_id}, kwargs={kwargs}")
            
            # 3. 작업 유형별 실행 분기
            error_message = None
            cancelled = False
            cancel_data_changed = False
            # 작업 결과 요약(새 도서 수/에러 수 등) - scan_history.result_summary로 남아 알림센터 "최근 완료"에 쓰인다.
            result_summary = None
            try:
                try:
                    if task_type == 'lazy_scan':
                        _process_lazy_scan(sq, task_id, **kwargs)
                    elif task_type == 'batch_book_scan':
                        result_summary = _process_batch_book_scan(sq, task_id, **kwargs)
                    elif task_type == 'library_scan':
                        result_summary = _process_library_scan(sq, **kwargs)
                    elif task_type == 'cover_scan':
                        _process_cover_scan(sq, **kwargs)
                    elif task_type == 'gdrive_copy':
                        _process_gdrive_copy(sq, task_id, **kwargs)
                    elif task_type == 'library_delete':
                        result_summary = _process_library_delete(sq, task_id, **kwargs)
                    elif task_type == 'library_transfer':
                        result_summary = _process_library_transfer(sq, task_id, **kwargs)
                    else:
                        error_message = f"Unknown task type: {task_type}"
                        sq.log(error_message)
                except ScanCancelledError as cancel_err:
                    cancelled = True
                    cancel_data_changed = getattr(cancel_err, 'data_changed', True)
                    sq.log(f"🛑 Task cancelled by user request: key={task_key}, type={task_type}, id={task_id} ({cancel_err})")
                except Exception as work_err:
                    import traceback
                    # 일부만 실패한 작업(예: 선택 도서 스캔)은 예외에 요약을 실어 보낸다.
                    result_summary = getattr(work_err, 'result_summary', None) or result_summary
                    tb_str = traceback.format_exc()
                    error_message = f"{work_err}\n{tb_str}"
                    sq.log(f"❌ Task processing crashed:\n{tb_str}")
            finally:
                # 4. 작업 결과 반영 (예외 발생 시에도 반드시 실행 보장)
                finished_str = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                result_status = 'cancelled' if cancelled else ('failed' if error_message else 'completed')
                sq.log(f"Task finishing: key={task_key}, type={task_type}, id={task_id}, status={result_status}")
                sq.log(f"Task result update begin: key={task_key}, type={task_type}, id={task_id}")
                from utils.redis_helper import redis_acquire_lock, redis_release_lock
                queue_gate_token = None
                try:
                    queue_gate_token = redis_acquire_lock("lock:db_write:general", ttl=60, wait_timeout=5.0)
                    if not queue_gate_token:
                        sq.log(f"Task result update gate busy: key={task_key}, type={task_type}, id={task_id}")
                        queue_gate_token = None
                    if cancelled:
                        ScannerQueueRepository.mark_task_cancelled(task_id, finished_str)
                    else:
                        ScannerQueueRepository.update_task_result(task_id, finished_str, error_message, result_summary=result_summary)
                except Exception as update_err:
                    sq.log(f"❌ ScannerQueueRepository result update failed: {update_err}")
                finally:
                    if queue_gate_token:
                        try:
                            redis_release_lock("lock:db_write:general", queue_gate_token)
                        except Exception:
                            pass
                sq.log(f"Task result update done: key={task_key}, type={task_type}, id={task_id}")

            # 다중 선택 스캔은 일부 항목이 실패해도 앞서 처리된 권의 DB 변경을 반영해야 한다.
            # 중단된 카테고리 스캔도 중단 전까지 등록한 도서가 있으면 캐시/요약 갱신은 한다
            # (VFS 갱신·폴더 목록 수집 중에 멈춘 경우는 바뀐 것이 없어 건너뛴다).
            cancelled_with_writes = cancelled and task_type in ('library_scan', 'cover_scan') and cancel_data_changed
            if ((not error_message or task_type == 'batch_book_scan') and not cancelled) or cancelled_with_writes:
                # 스캔 완료 시 신규 추가 도서 대시보드 캐시 무효화
                try:
                    from utils.redis_helper import redis_delete_pattern
                    target_db = kwargs.get('db_type', 'general')
                    recent_added_db_types = ['general', 'adult', 'audiobook', 'video'] if task_type == 'lazy_scan' else [target_db]
                    if task_type == 'library_transfer':
                        recent_added_db_types = [kwargs.get('from_type', target_db), kwargs.get('to_type', target_db)]
                    for recent_added_db_type in recent_added_db_types:
                        redis_delete_pattern(f"cache:recent_added*:{recent_added_db_type}:*")
                    from repositories.series_repository import SeriesRepository
                    from services.system_health_service import SystemHealthService, series_summary_health_key
                    summary_db_types = ['general', 'adult'] if task_type == 'lazy_scan' else list(recent_added_db_types)
                    for summary_db_type in summary_db_types:
                        if summary_db_type == 'audiobook':
                            continue
                        try:
                            started_at = time.perf_counter()
                            with SystemHealthService.track(*series_summary_health_key(summary_db_type)):
                                SeriesRepository.rebuild_summary(summary_db_type)
                            elapsed_ms = (time.perf_counter() - started_at) * 1000
                            sq.log(
                                f"Series summary rebuilt: db={summary_db_type}, "
                                f"elapsed_ms={elapsed_ms:.1f}"
                            )
                        except Exception as summary_err:
                            sq.log(f"Series summary rebuild failed: db={summary_db_type}, error={summary_err}")
                    from services.series_service import SeriesService
                    # 이 워커는 core.py가 subprocess.Popen으로 띄운 별도 OS 프로세스라
                    # 로컬 clear()만으로는 실제 요청을 받는 웹(Flask) 프로세스의 캐시가
                    # 지워지지 않는다. db_type을 넘겨 공유 epoch를 올려야 웹 프로세스도
                    # 스스로 무효화를 감지한다 (series_service.py의 "크로스 프로세스
                    # 캐시 무효화 신호" 참고) - 그래야 스캔 직후 새 표지가 재스캔 없이도
                    # 보인다.
                    for bumped_db_type in recent_added_db_types:
                        SeriesService.invalidate_all_books_cache(db_type=bumped_db_type)
                except Exception as cache_err:
                    sq.log(f"Failed to invalidate recently_added cache: {cache_err}")

            sq.log(f"Task finished: key={task_key}, type={task_type}, id={task_id}, status={result_status}")
            
        except Exception as loop_err:
            sq.log(f"Error in worker loop: {loop_err}")
            time.sleep(5.0)

    sq.log("Scanner worker process terminated gracefully.")


active_subprocess = None

# 실행 중인 subprocess를 취소 요청 감지 후 얼마나 자주 폴링할지 (초)
_CANCEL_POLL_INTERVAL = 2.0


def _lazy_scan_should_yield_to_priority_task(sq, sub_batch_count):
    """다음 lazy scan 서브-배치를 이어서 돌리기 전에, 라이브러리 스캔 등 우선순위가
    높은 작업이 대기 중인지 확인한다. 큐가 단일 워커라 실행 중인 서브-배치를 가로챌
    수는 없지만, 서브-배치 사이 이 지점에서는 양보할 수 있다 - 안 그러면 lazy scan이
    (커버 리사이즈 백필처럼 원래 몇 시간씩 걸리는 작업 포함) 큐를 계속 점유해서 사용자가
    요청한 스캔이 한참 뒤로 밀린다. 여기서 양보해도 lazy scan 쪽 진행 상황(체크포인트)은
    그대로 보존되어 있어 다음 기회에 정확히 이어서 진행된다."""
    try:
        from repositories.scanner_queue_repository import ScannerQueueRepository
        if ScannerQueueRepository.has_pending_priority_task():
            sq.log(f"⏸️ Pending priority work (library scan, etc.) detected - lazy scan session #{sub_batch_count} yields. It resumes at the next opportunity.")
            return True
    except Exception as yield_err:
        sq.log(f"[Lazy-Scanner] Failed to check for priority work (ignored, continuing): {yield_err}")
    return False


def _process_lazy_scan(sq, task_id, **kwargs):
    global active_subprocess, stop_requested
    from repositories.scanner_queue_repository import ScannerQueueRepository

    BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    script_path = os.path.join(BASE_DIR, 'tools', 'lazy_scanner.py')

    command = [sys.executable, script_path]
    command.extend(['--task-id', str(int(task_id))])
    db_type = kwargs.get('db_type')
    if db_type is not None:
        if db_type not in ('general', 'adult', 'audiobook'):
            raise ValueError(f"Unsupported Lazy-Scanner database type: {db_type}")
        command.extend(['--db-type', str(db_type)])

    book_ids = kwargs.get('book_ids')
    library_id = kwargs.get('library_id')
    series_name = kwargs.get('series_name')
    if book_ids is not None and (library_id is not None or series_name is not None):
        raise ValueError('Lazy-Scanner task cannot combine book IDs with a library or series target.')
    if series_name is not None and library_id is None:
        raise ValueError('Lazy-Scanner series target requires a library ID.')
    if book_ids is not None:
        if not isinstance(book_ids, list) or not book_ids:
            raise ValueError('Lazy-Scanner book_ids must be a non-empty list.')
        if db_type not in ('general', 'adult', 'audiobook'):
            raise ValueError('A supported db_type is required for targeted Lazy-Scanner tasks.')
        command.append('--book-ids')
        command.extend(str(int(book_id)) for book_id in book_ids)
    elif library_id is not None:
        if db_type not in ('general', 'adult', 'audiobook'):
            raise ValueError('A supported db_type is required for targeted Lazy-Scanner tasks.')
        command.extend(['--library-id', str(int(library_id))])
        if series_name is not None:
            series_name = str(series_name).strip()
            if not series_name:
                raise ValueError('Lazy-Scanner series_name must not be empty.')
            command.extend(['--series-name', series_name])

    sub_batch_count = 0
    env = os.environ.copy()
    env['PYTHONPATH'] = BASE_DIR + (os.pathsep + env.get('PYTHONPATH', ''))

    while not stop_requested:
        sub_batch_count += 1
        if sub_batch_count > 1:
            sq.log(f"🔄 Resuming sub-batch session #{sub_batch_count} after a 3-second RAM recovery cooldown...")
            time.sleep(3.0)

        active_subprocess = subprocess.Popen(
            command,
            cwd=BASE_DIR,
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            # text=True만 쓰면 이 파이프를 부모 프로세스의 로캘 기본 인코딩(한국어
            # Windows에서는 CP949)으로 디코딩한다 - 자식 쪽에서 UTF-8을 강제해도 이
            # 디코딩 단계는 별개라 stderr 중계(크래시 로그) 텍스트가 깨질 수 있었다.
            encoding='utf-8',
            errors='replace'
        )
        stdout_data = ""
        stderr_data = ""
        cancelled_now = False
        elapsed = 0.0
        try:
            # stdout은 lazy_scanner.py 자체가 setup_lazy_scanner_logging()으로 이미
            # logs/lazy_scanner.log에 전부 기록하므로, 여기서 media_server.log에 그대로
            # 다시 찍으면 같은 내용이 두 로그 파일에 중복된다. stderr(핸들링되지 않은
            # 예외/트레이스백처럼 lazy_scanner.log에 안 남을 수 있는 크래시)만 중계한다.
            # communicate(timeout=...)를 짧은 간격으로 반복 호출(폴링)하여, 최대 2시간까지
            # 블로킹 대기하는 대신 그 사이에도 취소 요청/서버 종료 플래그를 주기적으로 확인한다.
            # (TimeoutExpired 이후 communicate()를 다시 호출하는 것은 CPython에서 공식적으로
            # 지원하는 패턴이며, 이전까지 읽은 stdout/stderr 버퍼가 유실 없이 이어서 누적된다.)
            while True:
                try:
                    stdout_data, stderr_data = active_subprocess.communicate(timeout=_CANCEL_POLL_INTERVAL)
                    returncode = active_subprocess.returncode
                    break
                except subprocess.TimeoutExpired:
                    elapsed += _CANCEL_POLL_INTERVAL
                    if stop_requested or ScannerQueueRepository.is_cancel_requested(task_id):
                        cancelled_now = True
                        sq.log(f"🛑 Cancel request detected. Killing Lazy-Scanner subprocess (PID: {active_subprocess.pid})...")
                        active_subprocess.terminate()
                        try:
                            stdout_data, stderr_data = active_subprocess.communicate(timeout=5)
                        except subprocess.TimeoutExpired:
                            active_subprocess.kill()
                            stdout_data, stderr_data = active_subprocess.communicate(timeout=5)
                        returncode = active_subprocess.returncode
                        break
                    if elapsed >= 7200:
                        raise subprocess.TimeoutExpired(script_path, 7200)
            if stderr_data:
                for line in stderr_data.splitlines():
                    if line.strip():
                        sq.log(f"[Lazy-Scanner-Err] {line}")
        except subprocess.TimeoutExpired as te:
            sq.log(f"⏱️ Lazy-Scanner subprocess timed out (7200s): {te}")
            try:
                active_subprocess.kill()
                outs, errs = active_subprocess.communicate()
                if outs:
                    stdout_data = (stdout_data or "") + outs
                if errs:
                    stderr_data = (stderr_data or "") + errs
                    for line in errs.splitlines():
                        if line.strip():
                            sq.log(f"[Lazy-Scanner-Err] {line}")
            except Exception as kill_err:
                sq.log(f"[Lazy-Scanner] Error while terminating timed out process: {kill_err}")
            returncode = 'TIMEOUT'
        except Exception as pe:
            sq.log(f"Subprocess wait error: {pe}")
            try:
                active_subprocess.kill()
            except Exception:
                pass
            returncode = -1
        finally:
            active_subprocess = None

        if cancelled_now:
            raise ScanCancelledError(f"사용자 요청으로 lazy scan이 중지되었습니다 (서브-배치 #{sub_batch_count}).")

        if returncode == 'TIMEOUT':
            # 2시간 타임아웃은 스캔이 실패한 게 아니라 대상 도서 수가 많거나(원격 마운트 등으로)
            # 처리 속도가 느려 세션 예산을 다 못 채운 것뿐이므로, RAM 환수(코드 10)와 동일하게
            # 다음 서브-배치를 이어서 기동한다. 예전에는 여기서 RuntimeError를 던져 태스크 전체를
            # failed로 마킹하고 멈춰버렸다(자동 재개 없음) - 대량/원격 라이브러리에서 실제로 발생 확인됨.
            sq.log(f"⏱️ Session time limit (7200s) reached; force-stopping sub-batch session #{sub_batch_count}. Continuing with the next portion.")
            try:
                from repositories.scanner_queue_repository import ScannerQueueRepository
                task = ScannerQueueRepository.get_task_by_key('lazy_scan')
                if task and task.get('id'):
                    ScannerQueueRepository.update_task_status(task['id'], 'exit_pending', stage=f'시간 한도 재기동 (배치 #{sub_batch_count})')
            except Exception as st_err:
                sq.log(f"[Lazy-Scanner] Intermediate status update warning: {st_err}")
            if _lazy_scan_should_yield_to_priority_task(sq, sub_batch_count):
                break
            continue
        elif returncode == 10:
            sq.log(f"⚡ Sub-batch session #{sub_batch_count} finished (RAM recovered). Continuing with the next portion.")
            try:
                from repositories.scanner_queue_repository import ScannerQueueRepository
                task = ScannerQueueRepository.get_task_by_key('lazy_scan')
                if task and task.get('id'):
                    ScannerQueueRepository.update_task_status(task['id'], 'exit_pending', stage=f'RAM 환수 재기동 (배치 #{sub_batch_count})')
            except Exception as st_err:
                sq.log(f"[Lazy-Scanner] Intermediate status update warning: {st_err}")
            if _lazy_scan_should_yield_to_priority_task(sq, sub_batch_count):
                break
            continue
        elif returncode in (0, -15, -9, None):
            sq.log(f"✅ lazy_scanner completed gracefully (code: {returncode})")
            break
        else:
            err_msg = f"lazy_scanner failed with exit code {returncode}. Stderr: {stderr_data}"
            sq.log(f"❌ {err_msg}")
            raise RuntimeError(err_msg)

def _process_library_scan(sq, **kwargs):
    if _is_library_pending_delete(kwargs):
        sq.log(f"Library scan skipped: category {kwargs.get('library_id')} is being deleted or no longer exists.")
        return None
    from services.scheduler_service import run_scan_job
    # 가변 인자 딕셔너리를 그대로 포워딩하여 호출
    return run_scan_job(**kwargs)


def _update_batch_book_scan_stage(sq, task_id, stage):
    try:
        from repositories.scanner_queue_repository import ScannerQueueRepository
        ScannerQueueRepository.update_task_stage(task_id, stage)
    except Exception as error:
        sq.log(f"Failed to update batch book scan progress: {error}")


# Google이 403/429로 거부한 책이 이만큼 연속되면 남은 링크 책은 시도하지 않는다.
GDRIVE_BLOCK_STOP_COUNT = 3


def _process_batch_book_scan(sq, task_id, db_type='general', book_ids=None, **_kwargs):
    """선택 도서를 재스캔하며 현재 순번/작품명을 큐 진행 단계에 기록한다.

    PDF는 도서마다 프로세스를 따로 띄우지 않고 배치 안의 PDF 전부를 격리 프로세스 한 번으로 묶어
    표지를 추출한다(시리즈 스캔이 PDF 수만큼 동시 프로세스를 만들지 않도록). 나머지는 순차 처리한다.
    """
    from repositories.book_scan_repository import BookScanRepository
    from services.book_scan_service import BookScanService

    ids = []
    for raw_id in book_ids or []:
        try:
            book_id = int(raw_id)
        except (TypeError, ValueError):
            continue
        if book_id > 0 and book_id not in ids:
            ids.append(book_id)
    if not ids:
        raise ValueError('다중 스캔 작업에 유효한 도서 ID가 없습니다.')

    total = len(ids)
    books = {}
    for book_id in ids:
        try:
            if db_type == 'audiobook':
                from repositories.audiobook_repository import AudiobookRepository
                books[book_id] = AudiobookRepository.get_audiobook_by_id(book_id) or {}
                continue
            books[book_id] = BookScanRepository.get_book_basic_info_raw(db_type, book_id) or {}
        except Exception as lookup_error:
            books[book_id] = {}
            sq.log(f"Batch scan title lookup failed for book_id={book_id}: {lookup_error}")

    def get_title(book_id):
        return str((books.get(book_id) or {}).get('title') or '').strip() or f'도서 ID {book_id}'

    document_ids = []
    for book_id in ids:
        book = books.get(book_id) or {}
        if (str(book.get('file_format') or '').lower() == 'pdf'
                or str(book.get('file_path') or '').lower().endswith('.pdf')):
            document_ids.append(book_id)

    succeeded = 0
    failures = []
    if document_ids:
        _update_batch_book_scan_stage(
            sq, task_id, f'PDF 표지 일괄 추출 시작 · 0/{len(document_ids)}권'
        )
        try:
            _document_ok, document_message, document_covers = BookScanService.scan_document_books(
                db_type, document_ids, task_id=task_id
            )
            sq.log(f"Isolated PDF batch scan finished: {document_message}")
            for book_id in document_ids:
                if (document_covers or {}).get(book_id):
                    succeeded += 1
                else:
                    failure = f'{get_title(book_id)}: PDF 표지를 추출하지 못했습니다.'
                    failures.append(failure)
                    sq.log(f"Batch document cover scan failed: {failure}")
        except Exception as scan_error:
            for book_id in document_ids:
                failure = f'{get_title(book_id)}: {scan_error}'
                failures.append(failure)
                sq.log(f"Batch document cover scan raised an exception: {failure}")

    from utils.drive_helper import is_gdrive_url
    from services.gdrive_scan_fetch_service import GdriveBlockedError
    batch_started = time.perf_counter()
    gdrive_total = gdrive_ok = gdrive_failed = consecutive_blocks = 0
    not_tried = []

    completed = len(document_ids)
    for index, book_id in enumerate(ids, start=1):
        if book_id in document_ids:
            continue
        is_gdrive_book = db_type != 'audiobook' and is_gdrive_url((books.get(book_id) or {}).get('file_path'))
        if is_gdrive_book:
            gdrive_total += 1
            if consecutive_blocks >= GDRIVE_BLOCK_STOP_COUNT:
                not_tried.append(book_id)
                continue
        title = get_title(book_id)
        _update_batch_book_scan_stage(
            sq,
            task_id,
            f'선택 도서 스캔 {index}/{total} · {title} (완료 {completed}/{total})',
        )
        blocked = success = False
        try:
            success, message, _cover_image = BookScanService.scan_single_book(db_type, book_id)
            if success:
                succeeded += 1
            else:
                failure = f'{title}: {message or "스캔 실패"}'
                failures.append(failure)
                sq.log(f"Batch book scan failed: {failure}")
        except GdriveBlockedError as block_error:
            blocked = True
            failure = f'{title}: {block_error}'
            failures.append(failure)
            sq.log(f"Batch book scan blocked by Google: {failure}")
        except Exception as scan_error:
            failure = f'{title}: {scan_error}'
            failures.append(failure)
            sq.log(f"Batch book scan raised an exception: {failure}")
        completed += 1
        if is_gdrive_book:
            gdrive_ok += 1 if success else 0
            gdrive_failed += 0 if success else 1
            consecutive_blocks = consecutive_blocks + 1 if blocked else 0
            if consecutive_blocks == GDRIVE_BLOCK_STOP_COUNT:
                sq.log(f"Google blocked {consecutive_blocks} downloads in a row; skipping the remaining link books")

    if gdrive_total:
        from utils.gdrive_beta_log import beta_log
        beta_log('cover_scan.batch', db=db_type, task=task_id, books=gdrive_total, ok=gdrive_ok,
                 failed=gdrive_failed, not_tried=len(not_tried), stopped=bool(not_tried),
                 took=time.perf_counter() - batch_started)

    single_title = f' · {get_title(ids[0])}' if total == 1 else ''
    summary = f'선택 도서 스캔 완료{single_title} · 성공 {succeeded}/{total}, 실패 {len(failures)}'
    if not_tried:
        summary = (f'구글이 다운로드를 연속 {GDRIVE_BLOCK_STOP_COUNT}번 거부해 스캔을 멈췄습니다 · '
                   f'성공 {succeeded}/{total}, 실패 {len(failures)}, 시도 안 함 {len(not_tried)}. 나중에 다시 시도하세요')
    _update_batch_book_scan_stage(sq, task_id, summary)
    sq.log(summary)
    result_summary = {'books': total, 'succeeded': succeeded, 'errors': len(failures)}
    if not_tried:
        result_summary['not_tried'] = len(not_tried)
    if failures:
        failure_details = '; '.join(failures[:5])
        if len(failures) > 5:
            failure_details += f'; 외 {len(failures) - 5}건'
        failure_error = RuntimeError(f'{summary}: {failure_details}')
        failure_error.result_summary = result_summary
        raise failure_error
    return result_summary
    
def _process_cover_scan(sq, **kwargs):
    if _is_library_pending_delete(kwargs):
        sq.log(f"Cover scan skipped: category {kwargs.get('library_id')} is being deleted or no longer exists.")
        return
    from services.cover_scan_service import CoverScanService
    kwargs.pop('trigger_type', None)  # 큐 기록용(누가 등록했나) - 작업 함수 인자가 아니다
    CoverScanService.run_cover_scan_job(**kwargs)

def _process_gdrive_copy(sq, task_id, **kwargs):
    from services.gdrive_copy_service import GdriveCopyService
    kwargs.pop('trigger_type', None)
    GdriveCopyService.run_gdrive_copy_job(sq, task_id, **kwargs)


def _process_library_delete(sq, task_id, db_type='general', library_id=None, **_kwargs):
    from services.category_service import CategoryService
    from services.system_health_service import SystemHealthService
    last_report = [0.0]

    def reporter(text):
        # 묶음마다 쓰면 DB 쓰기만 늘어난다 - 2초에 한 번만 진행 단계를 기록한다.
        now = time.monotonic()
        if now - last_report[0] >= 2.0:
            last_report[0] = now
            _update_batch_book_scan_stage(sq, task_id, text)

    with SystemHealthService.track(f'library_delete:{db_type}', f'카테고리 삭제 ({db_type})'):
        result = CategoryService.run_library_delete_job(db_type, int(library_id), report_stage=reporter)
    sq.log(f"Library delete finished: db={db_type}, library_id={library_id}, deleted={result.get('deleted')}")
    return result


def _process_library_transfer(sq, task_id, from_type='general', to_type='adult', library_id=None,
                              target_library_id=None, **_kwargs):
    from services.category_service import CategoryService
    from services.system_health_service import SystemHealthService
    last_report = [0.0]

    def reporter(text):
        now = time.monotonic()
        if now - last_report[0] >= 2.0:
            last_report[0] = now
            _update_batch_book_scan_stage(sq, task_id, text)

    with SystemHealthService.track(f'library_transfer:{from_type}', f'카테고리 이동 ({from_type} → {to_type})'):
        result = CategoryService.run_library_transfer_job(
            from_type, to_type, int(library_id), int(target_library_id), report_stage=reporter
        )
    sq.log(f"Library transfer finished: {from_type}#{library_id} -> {to_type}#{target_library_id}, moved={result.get('moved')}")
    return result


def _requeue_pending_library_deletes(sq):
    """삭제·이동 표시(pending_delete 1·2)만 남고 작업이 없는 카테고리를 다시 등록한다 - 요청 시 등록 실패나
    작업 실패 뒤에도 워커가 다시 뜨면 삭제가 이어진다(이미 대기·실행 중이면 enqueue가 중복을 거부)."""
    from repositories.category_repository import CategoryRepository
    for db_type in ('general', 'adult', 'audiobook', 'video'):
        try:
            for library_id in CategoryRepository.get_pending_delete_library_ids(db_type):
                if sq.enqueue('library_delete', db_type=db_type, library_id=library_id, ensure_worker=False):
                    sq.log(f"Re-queued pending library delete: db={db_type}, library_id={library_id}")
            # DB 이동은 일반↔성인 사이만 있다
            for row in (CategoryRepository.get_pending_transfers(db_type) if db_type in ('general', 'adult') else []):
                if not row.get('transfer_target_id'):
                    continue
                to_type = 'adult' if db_type == 'general' else 'general'
                if sq.enqueue('library_transfer', db_type=db_type, from_type=db_type, to_type=to_type,
                              library_id=int(row['id']), target_library_id=int(row['transfer_target_id']),
                              ensure_worker=False):
                    sq.log(f"Re-queued pending library transfer: {db_type}#{row['id']} -> {to_type}#{row['transfer_target_id']}")
        except Exception as e:
            sq.log(f"Pending library delete check failed (ignored): db={db_type}, error={e}")


# 하위 호환성 유지를 위한 전역 싱글톤 인스턴스
scanner_queue = ScannerQueue()
