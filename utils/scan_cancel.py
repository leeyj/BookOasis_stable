# -*- coding: utf-8 -*-
"""Library scan cancel signal shared by the queue worker, the scan wrapper and the engine.

A cancel request reaches a running library scan in two ways:
- libraries.scan_status = 'cancelling' in the category's own DB (category menu / queue panel button)
- scanner_tasks.cancel_requested = 1 on the running queue row in the general DB (queue cancel API)

The queue row is deleted when the task finishes, so its flag never carries over to the next run.
This module stays import-light (no Flask, no scanner engine) so the web process can import it.
"""
import time

# 취소 확인 간격(초). 변경 없는 폴더는 매우 빨리 지나가므로 폴더 개수가 아니라 시간으로 잰다.
CANCEL_CHECK_INTERVAL = 2.0


class ScanCancelledError(Exception):
    """사용자가 실행 중인 태스크에 취소를 요청하여 안전 중단되었음을 나타내는 신호용 예외.

    data_changed: 멈추기 전에 DB를 바꿨을 수 있는지. False면 큐 워커가 완료 후처리(시리즈 요약 재생성,
    목록 캐시 무효화)를 건너뛴다 - 바뀐 것이 없는데 수 초씩 요약을 다시 만들지 않게.
    """

    def __init__(self, message='', data_changed=True):
        super().__init__(message)
        self.data_changed = data_changed


def library_scan_task_key(db_type, library_id):
    return f"library_scan_{db_type}_{library_id}"


def cover_scan_task_key(db_type, library_id):
    return f"cover_scan_{db_type}_{library_id}"


class LibraryScanCancelWatch:
    def __init__(self, db_type, library_id, interval=CANCEL_CHECK_INTERVAL, clock=time.monotonic, task_key=None):
        self.db_type = db_type
        self.library_id = library_id
        # 큐 행 키: 카테고리 스캔이 기본, 표지 스캔은 cover_scan_task_key()를 넘긴다
        self.task_key = task_key or library_scan_task_key(db_type, library_id)
        self.interval = interval
        self._clock = clock
        self._last_check = None

    def requested(self):
        """Query both cancel signals now. Each read uses its own short connection: the scanner's
        long-lived connection would not see other sessions' commits (WAL / REPEATABLE READ snapshot)."""
        import database
        try:
            conn = database.get_connection(self.db_type)
            try:
                cur = conn.cursor()
                cur.execute("SELECT scan_status FROM libraries WHERE id = ?", (self.library_id,))
                row = cur.fetchone()
                if row and row['scan_status'] == 'cancelling':
                    return True
            finally:
                conn.close()

            conn = database.get_connection('general')
            try:
                cur = conn.cursor()
                cur.execute(
                    "SELECT 1 FROM scanner_tasks WHERE task_key = ? AND cancel_requested = 1 "
                    "AND status IN ('running', 'exit_pending')",
                    (self.task_key,),
                )
                return cur.fetchone() is not None
            finally:
                conn.close()
        except Exception as error:
            print(f"[Scanner-Cancel] ⚠️ Error while checking cancel state (ignored, continuing): {error}")
            return False

    def check(self, where, data_changed=True):
        """Raise ScanCancelledError if a cancel was requested. Queries at most once per interval.
        data_changed: whether this scan may already have written to the DB at this point."""
        now = self._clock()
        if self._last_check is not None and now - self._last_check < self.interval:
            return
        self._last_check = now
        if self.requested():
            print(f"[Scanner-Cancel] 🛑 Cancel request detected ({where}).")
            raise ScanCancelledError(f"사용자 요청으로 스캔이 중지되었습니다 ({where}).", data_changed=data_changed)


def reset_scan_status_after_cancel(db_type, library_id):
    """Put the category back to 'ready' after a cancelled scan (keeps last_scanned_at untouched)."""
    import database
    conn = database.get_connection(db_type)
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE libraries SET scan_status = 'ready' WHERE id = ? AND scan_status IN ('scanning', 'cancelling')",
            (library_id,),
        )
        conn.commit()
    finally:
        conn.close()
