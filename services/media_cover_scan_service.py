# -*- coding: utf-8 -*-
"""Cover-only scan for audiobook and video-course categories.

Same contract as the book cover scan (tools/scanner core.scan_library_covers_only): for every
registered item, pick the cover source again and rebuild its cover cache, without touching
tracks/episodes or other metadata. Picking reads only metadata files and the folder listing
(no audio/video file reads), so it costs about what the book scan pays for kavita.yaml.
"""
import os
import time

from utils.cover_helper import poster_fetch_scope, rebuild_poster_cache
from utils.drive_helper import is_remote_path
from utils.scan_cancel import ScanCancelledError

CATEGORY_BY_DB_TYPE = {'audiobook': 'audio', 'video': 'video'}


def _repo(db_type):
    if db_type == 'audiobook':
        from repositories.audiobook_repository import AudiobookRepository
        return AudiobookRepository
    from repositories.video_repository import VideoRepository
    return VideoRepository


def _inside(path, folder):
    return bool(path) and os.path.normpath(str(path)).startswith(folder + os.sep)


def _pick_source(db_type, row, music):
    """(새 표지 소스, metadata.json 내장 표지 base64). 폴더에 닿지 못하면 기존 소스를 그대로 쓴다."""
    folder = os.path.normpath(str(row['folder_path']))
    current = row.get('poster') or ''
    if int(row.get('metadata_locked') or 0) or not os.path.isdir(folder):
        # 수동으로 고친 표지(잠금)는 다시 고르지 않는다. 구글 링크 강좌·끊긴 마운트는 폴더를 볼 수 없다.
        return current, None
    if db_type == 'audiobook':
        from services.audiobook_scanner import resolve_audiobook_poster
        poster, preloaded = resolve_audiobook_poster(folder, music=music)
        if not poster and music and _inside(current, folder):
            # 음악: 표지 스캔은 곡 파일을 보지 않으므로 일반 스캔이 고른 첫 곡(내장 아트) 소스를 유지한다
            return current, None
        return poster, preloaded
    from services.video_scanner import resolve_course_poster
    return resolve_course_poster(folder), None


def scan_media_library_covers(db_type, library_id, cancel_watch=None):
    """오디오북/영상 카테고리 하나의 표지를 다시 고르고 캐시를 다시 만든다. 결과 요약 dict를 돌려준다.
    cancel_watch(utils.scan_cancel.LibraryScanCancelWatch): 중단되면 ScanCancelledError를 올린다. 이미 만든 표지는 그대로 둔다."""
    if db_type not in CATEGORY_BY_DB_TYPE:
        raise ValueError(f'unsupported db_type for media cover scan: {db_type}')
    import base64
    category = CATEGORY_BY_DB_TYPE[db_type]
    repo = _repo(db_type)
    music = False
    if db_type == 'audiobook':
        from services.category_service import CategoryService
        music = CategoryService.is_music_library(library_id)

    rows = [r for r in repo.get_folder_rows(library_id) if not int(r.get('is_deleted') or 0)]
    started = time.perf_counter()
    summary = {'items': len(rows), 'made': 0, 'kept': 0, 'none': 0, 'failed': 0, 'deferred': 0, 'skipped': 0,
               'source_changed': 0}
    print(f"[MediaCoverScan] start db={db_type} library_id={library_id} items={len(rows)} music={music}")

    with poster_fetch_scope():
        for row in rows:
            if cancel_watch is not None:
                try:
                    cancel_watch.check('media cover-only scan')
                except ScanCancelledError as cancel_err:
                    done = sum(summary[k] for k in ('made', 'kept', 'none', 'failed', 'deferred', 'skipped'))
                    print(f"[MediaCoverScan] cancelled db={db_type} library_id={library_id} processed={done}/{len(rows)}")
                    cancel_err.data_changed = (summary['made'] + summary['none'] + summary['source_changed']) > 0
                    raise
            folder = os.path.normpath(str(row['folder_path']))
            try:
                poster, preloaded_b64 = _pick_source(db_type, row, music)
                if (poster or '') != (row.get('poster') or ''):
                    repo.update_poster(row['id'], poster)
                    summary['source_changed'] += 1
                    print(f"[MediaCoverScan] source changed id={row['id']} from={row.get('poster') or ''} to={poster or ''}")
                preloaded = base64.b64decode(preloaded_b64) if preloaded_b64 else None
                state = rebuild_poster_cache(
                    poster, category, library_id, preloaded_bytes=preloaded,
                    # 원격 곡 파일은 태그만 읽어도 전체를 받게 된다(일반 스캔과 같은 규칙)
                    skip_audio_reads=is_remote_path(folder))
            except Exception as e:
                print(f"[MediaCoverScan] failed id={row.get('id')} folder={folder}: {e}")
                state = 'failed'
            summary[state] = summary.get(state, 0) + 1
            if state in ('made', 'none'):
                try:
                    repo.touch_updated_at(row['id'])
                except Exception as e:
                    print(f"[MediaCoverScan] touch failed id={row.get('id')}: {e}")
            if state == 'failed':
                print(f"[MediaCoverScan] cover not rebuilt id={row.get('id')} source={row.get('poster') or ''}")

    summary['elapsed_ms'] = int((time.perf_counter() - started) * 1000)
    print(f"[MediaCoverScan] done db={db_type} library_id={library_id} " +
          " ".join(f"{k}={v}" for k, v in summary.items()))
    return summary
