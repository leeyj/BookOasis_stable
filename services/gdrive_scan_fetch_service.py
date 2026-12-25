# -*- coding: utf-8 -*-
"""
gdrive_scan_fetch_service.py – 즉시 스캔(한 권/선택 도서)이 gdrive 공유 링크 책의 파일을 받아오는 곳.

예전에는 API 키로 받아서(utils.drive_helper.resolve_gdrive_local_path) 여러 권을 이어 받으면 Google이
403으로 막았다(2026-12-24 실측: 100권 중 16번째부터 85권 연속 403). 지금은 뷰어처럼 카테고리에 연결된
로그인 rclone 리모트로 받는다. API 키는 리모트가 없는 옛 카테고리에만 쓴다.

받은 파일은 표지를 만든 뒤 바로 지운다. 뷰어 캐시(용량 상한이 있음)에 넣으면 대량 스캔이 사용자가 읽던
책을 밀어내기 때문이다. 뷰어가 이미 받아 둔 사본이 있으면 그것을 읽기만 한다.
"""
import os
import re
import shutil
import tempfile
import time
from contextlib import contextmanager

from repositories.category_repository import CategoryRepository
from repositories.gdrive_book_copy_repository import GdriveBookCopyRepository
from services.gdrive_view_copy_service import view_cache_root
from utils import drive_helper
from utils.gdrive_beta_log import beta_log
from utils.rclone_gdrive_copy import rclone_download_file_by_id, rclone_download_folder_images

# 워커가 강제 종료돼 남은 임시 폴더를 다음 스캔 때 지우는 기준(초).
STALE_TEMP_SECONDS = 6 * 3600

_BLOCK_STATUS_RE = re.compile(r'(?:Error|code)\s+(403|429)\b')
_BLOCK_REASON_RES = (
    re.compile(r'"reason":\s*"(\w+)"'),
    re.compile(r'Error (?:403|429):[^\n]*,\s*(\w+)\s*$', re.MULTILINE),
)


class GdriveFetchError(Exception):
    """원격 파일을 받지 못함. str()은 사용자에게 보여 줄 문장이다."""


class GdriveBlockedError(GdriveFetchError):
    """Google이 403/429로 다운로드를 거부함. 선택 도서 스캔이 연속 횟수를 세어 중단한다."""


def block_reason(error_text):
    """오류 문장이 403/429 거부면 '403 downloadQuotaExceeded' 같은 짧은 사유를, 아니면 ''를 반환한다."""
    text = str(error_text or '')
    status = _BLOCK_STATUS_RE.search(text)
    if not status:
        return ''
    for pattern in _BLOCK_REASON_RES:
        reason = pattern.search(text)
        if reason:
            return f'{status.group(1)} {reason.group(1)}'
    if re.search(r'automated queries|<title>\s*Sorry', text, re.IGNORECASE):
        return f'{status.group(1)} sorryPage'
    return status.group(1)


def _temp_root():
    return os.path.join(drive_helper.MEDIA_SERVER_DIR, 'cache', 'gdrive_scan')


def _remove_stale_temp_dirs(root):
    try:
        for name in os.listdir(root):
            path = os.path.join(root, name)
            if time.time() - os.path.getmtime(path) > STALE_TEMP_SECONDS:
                shutil.rmtree(path, ignore_errors=True)
    except OSError:
        pass


def _existing_view_copy(db_type, book_id, library_id):
    """뷰어가 받아 둔 사본이 있으면 그 파일(이미지 폴더 책은 폴더) 경로를 반환한다."""
    row = GdriveBookCopyRepository.get_by_book_id(db_type, book_id)
    local_path = (row or {}).get('local_path')
    if not local_path or row.get('status') != 'copied':
        return None
    cache_dir = os.path.normpath(view_cache_root(db_type, library_id)) + os.sep
    if not os.path.normpath(local_path).startswith(cache_dir):
        return None
    if local_path.lower().endswith('.imgdir'):
        local_path = os.path.dirname(local_path)
    return local_path if os.path.exists(local_path) else None


def _size_mb(path):
    if os.path.isdir(path):
        return sum(os.path.getsize(os.path.join(dp, f)) for dp, _d, fs in os.walk(path) for f in fs) / 1e6
    return os.path.getsize(path) / 1e6


def _download(remote, file_path, base_path, file_id, is_imgdir, temp_dir):
    if not remote:
        errors = []
        resolved = drive_helper.resolve_gdrive_local_path(file_path, errors=errors)
        if resolved == file_path:
            raise RuntimeError(errors[0] if errors else 'API 키 다운로드 실패')
        return resolved
    if is_imgdir:
        local_dir = os.path.join(temp_dir, 'images')
        rclone_download_folder_images(remote, file_id, local_dir, drive_helper.GDRIVE_IMAGE_EXTENSIONS)
        return local_dir
    local_path = os.path.join(temp_dir, f'{file_id}{os.path.splitext(base_path)[1].lower()}')
    rclone_download_file_by_id(remote, file_id, local_path)
    return local_path


@contextmanager
def fetched_for_scan(db_type, book_id, file_path, library_id):
    """gdrive 가상 경로의 실제 파일(이미지 폴더 책은 폴더) 로컬 경로를 빌려준다. 블록을 나가면 임시 파일을 지운다.

    실패하면 GdriveFetchError, 그중 Google이 403/429로 거부한 것은 GdriveBlockedError를 낸다."""
    base_path, file_id = drive_helper.split_gdrive_file_id(file_path)
    if not file_id:
        raise GdriveFetchError('원격(Google Drive) 파일 ID가 없어 받을 수 없습니다.')
    is_imgdir = base_path.lower().endswith('.imgdir')
    kind = 'imgdir' if is_imgdir else (os.path.splitext(base_path)[1].lower().lstrip('.') or 'file')

    existing = _existing_view_copy(db_type, book_id, library_id)
    if existing:
        beta_log('cover_scan.fetch', db=db_type, lib=library_id, book=book_id, via='view_cache', kind=kind,
                 mb=_size_mb(existing), took=0.0)
        yield existing
        return

    library = CategoryRepository.get_library_by_id(db_type, library_id) or {}
    remote = library.get('gdrive_copy_remote')
    via = 'rclone' if remote else 'api_key'
    root = _temp_root()
    os.makedirs(root, exist_ok=True)
    _remove_stale_temp_dirs(root)
    temp_dir = tempfile.mkdtemp(prefix='scan_', dir=root)
    try:
        started = time.time()
        try:
            local_path = _download(remote, file_path, base_path, file_id, is_imgdir, temp_dir)
        except Exception as error:
            # rclone 오류는 메시지가 앞부분만 담겨 있어, 판정에는 전체 stderr를 쓴다.
            reason = block_reason(getattr(error, 'stderr', '') or error)
            beta_log('cover_scan.fetch_failed', db=db_type, lib=library_id, book=book_id, via=via, kind=kind,
                     took=time.time() - started, blocked=bool(reason), reason=reason or '-', err=error)
            if reason:
                raise GdriveBlockedError(f'구글이 다운로드를 거부했습니다 ({reason}).') from error
            raise GdriveFetchError('원격(Google Drive) 파일을 받아오지 못했습니다.') from error
        beta_log('cover_scan.fetch', db=db_type, lib=library_id, book=book_id, via=via, kind=kind,
                 mb=_size_mb(local_path), took=time.time() - started)
        yield local_path
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)
