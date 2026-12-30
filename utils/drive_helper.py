import os
import platform
import sys

MEDIA_SERVER_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


_REMOTE_FS_TYPES = ('fuse.rclone', 'rclone', 'cifs', 'nfs', 'nfs4', 'davfs', 'smbfs', 'fuse', 'sshfs')
_RCLONE_VFS_FS_TYPES = ('fuse.rclone', 'rclone')


def _decode_mount_token(token):
    """Decode escaped mount path tokens from /proc/mounts (e.g. \040 -> space)."""
    if not token or '\\' not in token:
        return token

    out = []
    i = 0
    length = len(token)
    while i < length:
        ch = token[i]
        if ch == '\\' and i + 3 < length:
            octal = token[i + 1:i + 4]
            if all(c in '01234567' for c in octal):
                out.append(chr(int(octal, 8)))
                i += 4
                continue
        out.append(ch)
        i += 1
    return ''.join(out)


def _iter_mounts():
    """Yield tuples of (mount_point, fstype) from /proc/mounts."""
    if not os.path.exists('/proc/mounts'):
        return

    try:
        with open('/proc/mounts', 'r', encoding='utf-8') as f:
            for line in f:
                parts = line.split()
                if len(parts) < 3:
                    continue
                mount_point = _decode_mount_token(parts[1])
                fstype = parts[2].lower()
                yield mount_point, fstype
    except Exception as e:
        print(f"[drive_helper] Failed to parse mounts: {e}")


def _is_same_or_subpath(path, root):
    """Return True if path is equal to root or inside root directory."""
    try:
        path_norm = os.path.normcase(os.path.realpath(os.path.abspath(path)))
        root_norm = os.path.normcase(os.path.realpath(os.path.abspath(root)))
        return os.path.commonpath([path_norm, root_norm]) == root_norm
    except Exception:
        # Fallback for invalid path edge-cases.
        path_norm = os.path.normcase(os.path.abspath(path))
        root_norm = os.path.normcase(os.path.abspath(root))
        return path_norm == root_norm or path_norm.startswith(root_norm + os.sep)


def _find_best_mount_point(path, fs_type_markers):
    """Find the longest matching mount point that contains path for the given fs type markers."""
    best = ''
    for mount_point, fstype in _iter_mounts() or []:
        if mount_point == '/':
            continue
        if not any(t in fstype for t in fs_type_markers):
            continue
        if _is_same_or_subpath(path, mount_point) and len(mount_point) > len(best):
            best = mount_point
    return best


def _find_best_remote_mount_point(path):
    """Find the longest matching generic remote/network mount point that contains path."""
    return _find_best_mount_point(path, _REMOTE_FS_TYPES)


def _find_best_rclone_mount_point(path):
    """Find the longest matching rclone VFS mount point that contains path."""
    return _find_best_mount_point(path, _RCLONE_VFS_FS_TYPES)

def gdrive_link_beta_enabled():
    """구글 드라이브 링크 카테고리/복사 기능(클로즈 베타)을 켤지. 전용 옵션 GDRIVE_LINK_BETA=true로 켠다.
    예전부터 이 기능들을 가리던 DEVELOP=true도 계속 인정한다(기존 테스트 서버 호환)."""
    def _on(name):
        return os.environ.get(name, 'false').strip().lower() == 'true'
    return _on('GDRIVE_LINK_BETA') or _on('DEVELOP')

import re
import json
import urllib.request
import urllib.parse
import urllib.error
import time
from concurrent.futures import ThreadPoolExecutor, as_completed

SUPPORTED_EXTENSIONS = ('.zip', '.cbz', '.rar', '.cbr', '.epub', '.pdf', '.txt', '.yaml', '.xml', '.json')

# 서브폴더 하나당 API/HTTP 요청 1번인 waterfall 구조라, 깊고 넓은 트리는 순차 재귀 시 매우
# 느려진다. 같은 depth의 형제 서브폴더들은 서로 의존관계가 없으므로 스레드풀로 동시 처리한다.
GDRIVE_SCAN_WORKERS = max(1, int(os.getenv('GDRIVE_SCAN_WORKERS', '4') or '4'))

# 수천 개 폴더를 도는 대형 공유 폴더에서 files.list 한 페이지가 가끔 10초를 넘겨 타임아웃
# 나는 것이 실측됨 (.21, 1.5천 시리즈). 한 번 실패로 HTML 폴백(최대 ~50개)에 넘어가면 목록이
# 잘리므로, 일시 오류는 재시도한다.
GDRIVE_API_PAGE_TIMEOUT = 20
GDRIVE_API_PAGE_ATTEMPTS = 3


def _fetch_drive_api_page(url):
    last_error = None
    for attempt in range(GDRIVE_API_PAGE_ATTEMPTS):
        try:
            with urllib.request.urlopen(urllib.request.Request(url), timeout=GDRIVE_API_PAGE_TIMEOUT) as resp:
                return json.loads(resp.read().decode('utf-8'))
        except urllib.error.HTTPError as e:
            # 404/400 등은 재시도해도 같으므로 바로 올린다. 403(rate limit)/429/5xx만 재시도.
            if e.code not in (403, 429) and e.code < 500:
                raise
            last_error = e
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            last_error = e
        time.sleep(1.5 * (attempt + 1))
    raise last_error

def extract_gdrive_folder_id(path_or_url):
    """
    구글 드라이브 공유 URL 또는 문자열에서 폴더 ID를 추출합니다.
    """
    if not path_or_url:
        return None
    raw = str(path_or_url).strip()
    match = re.search(r'folders/([a-zA-Z0-9_-]+)', raw)
    if match:
        return match.group(1)
    if re.match(r'^[a-zA-Z0-9_-]{20,}$', raw):
        return raw
    return None


# 공개 웹 폴더 뷰가 SSR로 내려주는 항목 수의 관측된 상한. 실제 폴더 항목 수가 이 값 근처거나
# 넘으면, 나머지는 브라우저가 스크롤 시 비공식 batchexecute API로 추가 로드하는 부분이라
# 이 스크래핑 폴백에는 아예 안 잡힐 가능성이 높다 (완전한 페이지네이션은 리버스엔지니어링이
# 필요해 안정성 문제로 보류 — 대신 잘림을 감지해 경고만 남긴다).
HTML_SCRAPE_SUSPECTED_PAGE_SIZE = 50


def _fetch_subfolders_parallel(sub_specs, depth, max_depth, visited_folders, truncation_warnings, listing_errors):
    """같은 depth의 형제 서브폴더들을 스레드풀로 동시에 재귀 탐색한다.

    visited_folders(set)/truncation_warnings(list)에 대한 동시 append/add는 각각의 개별
    연산이 원자적이라 손상 위험은 없고, 최악의 경우도 극히 드문 폴더 ID 경합으로 인한
    약간의 중복 요청 정도라 별도 락 없이도 충분하다.
    """
    if not sub_specs:
        return []

    results = []
    with ThreadPoolExecutor(max_workers=min(GDRIVE_SCAN_WORKERS, len(sub_specs))) as executor:
        futures = {
            executor.submit(
                fetch_gdrive_folder_files, sub_id, sub_rel, depth + 1, max_depth,
                visited_folders, truncation_warnings, listing_errors
            ): sub_rel
            for sub_id, sub_rel in sub_specs
        }
        for future in as_completed(futures):
            sub_rel = futures[future]
            try:
                results.extend(future.result())
            except Exception as e:
                print(f"[gdrive_helper ⚠️] Parallel subfolder listing failed ('{sub_rel}'): {e}")
                listing_errors.append(f"{sub_rel}: {e}")
    return results


def fetch_gdrive_folder_files(folder_id_or_url, parent_subpath="", depth=0, max_depth=4, visited_folders=None, truncation_warnings=None, listing_errors=None):
    """
    Google Drive REST API (또는 웹 파싱 폴백)를 호출하여 하위 폴더(Subfolders)까지 재귀 수집합니다.

    listing_errors(list)를 넘기면 목록이 불완전할 수 있는 폴더(API 실패 후 HTML 폴백, 잘림 의심,
    하위 탐색 실패)가 여기에 쌓인다 — 스캐너는 이게 비어있지 않으면 삭제 동기화를 건너뛴다.
    """
    if depth > max_depth:
        print(f"[gdrive_helper] ⚠️ Exceeded the maximum depth ({max_depth}).")
        return []

    folder_id = extract_gdrive_folder_id(folder_id_or_url)
    if not folder_id:
        print(f"[gdrive_helper] ⚠️ Could not extract a valid folder ID: {folder_id_or_url}")
        return []

    if visited_folders is None:
        visited_folders = set()

    if truncation_warnings is None:
        truncation_warnings = []

    if listing_errors is None:
        listing_errors = []

    if folder_id in visited_folders:
        return []
    visited_folders.add(folder_id)

    from dotenv import load_dotenv
    load_dotenv(os.path.join(MEDIA_SERVER_DIR, '.env'))

    api_key = os.getenv('GDRIVE_API_KEY') or os.getenv('GOOGLE_API_KEY')
    files_result = []

    # 1. API Key 방식 (하위 폴더 계층 정밀 재귀 탐색)
    if api_key:
        try:
            print(f"[gdrive_helper] 🔑 Listing with API key: folder_id={folder_id} (depth={depth})")
            query = urllib.parse.quote(f"'{folder_id}' in parents and trashed = false")
            fields = urllib.parse.quote("nextPageToken,files(id,name,mimeType,size,modifiedTime,webContentLink,thumbnailLink)")

            # 한 번의 files.list 호출은 pageSize(최대 1000)만큼만 돌려주므로, 항목이 그보다
            # 많은 폴더는 nextPageToken이 없어질 때까지 계속 이어서 호출해야 전체 목록이 잡힌다.
            # (예전엔 첫 페이지만 읽고 끝내서 큰 폴더의 하위 항목이 조용히 누락됐었음)
            page_token = None
            items = []
            page_count = 0
            while True:
                page_count += 1
                # 공유 드라이브(Shared Drive) 안의 폴더는 이 두 플래그가 없으면 에러 없이 빈 목록이 온다.
                url = (f"https://www.googleapis.com/drive/v3/files?q={query}&fields={fields}&key={api_key}&pageSize=1000"
                       "&supportsAllDrives=true&includeItemsFromAllDrives=true")
                if page_token:
                    url += f"&pageToken={urllib.parse.quote(page_token)}"

                data = _fetch_drive_api_page(url)

                page_items = data.get('files', [])
                items.extend(page_items)
                print(f"[gdrive_helper] 🔑 API page {page_count}: {len(page_items)} items ({len(items)} total, folder_id={folder_id})")

                page_token = data.get('nextPageToken')
                if not page_token:
                    break

            sub_specs = []
            for item in items:
                name = item.get('name', '')
                mime = item.get('mimeType', '')
                item_id = item.get('id', '')

                if mime == 'application/vnd.google-apps.folder':
                    if item_id not in visited_folders:
                        sub_rel = os.path.join(parent_subpath, name) if parent_subpath else name
                        sub_specs.append((item_id, sub_rel))
                elif any(name.lower().endswith(ext) for ext in SUPPORTED_EXTENSIONS):
                    item['rel_folder'] = parent_subpath
                    files_result.append(item)

            files_result.extend(_fetch_subfolders_parallel(sub_specs, depth, max_depth, visited_folders, truncation_warnings, listing_errors))

            if files_result and depth == 0:
                print(f"[gdrive_helper] ✅ Collected {len(files_result)} books through the Google API! ({page_count} pages)")
            elif depth == 0:
                print(f"[gdrive_helper ⚠️] Google API returned no supported books for folder_id={folder_id} "
                      f"({len(items)} top-level items) — check sharing ('anyone with the link') and file extensions.")
            return files_result
        except Exception as e:
            print(f"[gdrive_helper ⚠️] API Key fetch warning: {e}")
            # 이 폴더는 HTML 폴백(페이지네이션 없음)으로만 채워지므로 목록이 완전하다고 볼 수 없다.
            listing_errors.append(f"{parent_subpath or '(root)'}: API listing failed ({e})")
            files_result = []

    # 2. 웹 공개 스크래핑 폴백 (data-id 기반 정밀 파서)
    # 구글 드라이브 HTML의 <tr data-selectable data-id="..." data-target="doc"> 블록에서
    # data-id(파일/폴더 실제 ID)와 aria-label(파일명 + 타입 힌트)을 동시에 추출합니다.
    # aria-label이 "Shared folder" 또는 "폴더"로 끝나면 서브폴더, 그 외는 파일입니다.
    try:
        url = f"https://drive.google.com/drive/folders/{folder_id}"
        print(f"[gdrive_helper] 🌐 Trying the public web parser: folder_id={folder_id} (depth={depth})")
        req = urllib.request.Request(url, headers={
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
            'Accept-Language': 'ko-KR,ko;q=0.9,en-US;q=0.8,en;q=0.7'
        })
        with urllib.request.urlopen(req, timeout=15) as resp:
            html = resp.read().decode('utf-8', errors='ignore')
        print(f"[gdrive_helper DEBUG] HTML fetched: {len(html):,} bytes")

        # <tr data-selectable data-id="REAL_ID" data-target="doc"> 블록 전체 파싱
        # → data-id에 파일/폴더 실제 Google ID가 온전히 들어있음
        tr_pattern = re.compile(
            r'<tr\s[^>]*data-selectable[^>]*data-id="(1[a-zA-Z0-9_-]{20,})"[^>]*>',
            re.IGNORECASE
        )

        seen_ids = set()
        seen_filenames = set()
        folders_to_recurse = []

        for m in tr_pattern.finditer(html):
            item_id = m.group(1)
            if item_id in seen_ids or item_id == folder_id:
                continue

            # <tr> 블록 내부 최대 3000자 분석
            block = html[m.start(): m.start() + 3000]
            block_end = block.find('</tr>')
            if block_end != -1:
                block = block[:block_end + 6]

            # aria-label에서 항목명 + 타입 힌트 추출
            al_match = re.search(r'aria-label="([^"]+)"', block)
            if not al_match:
                print(f"[gdrive_helper DEBUG] No aria-label: id={item_id}")
                continue

            raw_label = al_match.group(1)
            seen_ids.add(item_id)

            # ── 서브폴더 판정: "Shared folder" / "폴더" 키워드 ──
            is_subfolder = bool(re.search(r'(?:Shared folder|공유 폴더|\s폴더)$', raw_label, re.IGNORECASE))

            if is_subfolder:
                # 폴더명 추출 (끝의 타입 설명 제거)
                folder_name = re.sub(r'\s+(?:Shared folder|공유 폴더|폴더)$', '', raw_label, flags=re.IGNORECASE).strip()
                if item_id not in visited_folders:
                    print(f"[gdrive_helper] 📁 Subfolder found: '{folder_name}' (ID: {item_id})")
                    folders_to_recurse.append((item_id, folder_name))
            else:
                # 파일명 추출 (접미사 설명 제거)
                fname = re.split(r'\s+(?:Compressed|Binary|Shared|공유됨|압축|archive)', raw_label)[0].strip()
                fname_key = fname.lower()

                # 지원 확장자 필터링
                if not any(fname_key.endswith(ext) for ext in SUPPORTED_EXTENSIONS):
                    print(f"[gdrive_helper DEBUG] Skipping unsupported extension: '{fname}'")
                    continue

                if fname_key not in seen_filenames:
                    seen_filenames.add(fname_key)
                    print(f"[gdrive_helper] 📄 File found: '{fname}' (ID: {item_id}, folder='{parent_subpath}')")
                    files_result.append({
                        'id': item_id,   # 실제 Google Drive 파일 ID
                        'name': fname,
                        'size': 0,
                        'modifiedTime': '',
                        'rel_folder': parent_subpath
                    })

        print(f"[gdrive_helper DEBUG] depth={depth}: {len(files_result)} files, {len(folders_to_recurse)} subfolders found")

        # 잘림 감지: 이 depth에서 스크래핑으로 잡은 항목(파일+서브폴더) 수가 관측 상한 근처면,
        # 나머지는 브라우저 스크롤 시에만 로드되는 부분이라 이 요청 한 번으로는 못 잡았을 가능성이 높다.
        total_items_this_level = len(seen_ids)
        if total_items_this_level >= HTML_SCRAPE_SUSPECTED_PAGE_SIZE:
            warn_path = parent_subpath or '(루트)'
            print(
                f"[gdrive_helper] ⚠️ Possibly truncated: {total_items_this_level} items found in folder '{warn_path}' - "
                f"HTML scraping does not support pagination, so anything beyond this may be missing. "
                f"Set GDRIVE_API_KEY/GOOGLE_API_KEY if you need complete results."
            )
            truncation_warnings.append((warn_path, total_items_this_level))
            listing_errors.append(f"{warn_path}: possibly truncated HTML listing ({total_items_this_level} items)")

        # 감지된 서브폴더들을 병렬로 재귀 진입
        sub_specs = [
            (sub_id, os.path.join(parent_subpath, sub_name) if parent_subpath else sub_name)
            for sub_id, sub_name in folders_to_recurse
        ]
        files_result.extend(_fetch_subfolders_parallel(sub_specs, depth, max_depth, visited_folders, truncation_warnings, listing_errors))

        if depth == 0:
            print(f"[gdrive_helper] 🎯 Total books collected: {len(files_result)}")
            if truncation_warnings:
                affected = ', '.join(f"'{p}'({n}개)" for p, n in truncation_warnings)
                print(
                    f"[gdrive_helper] ⚠️⚠️ Possible truncation summary: items may be missing in {len(truncation_warnings)} folders "
                    f"- {affected}. Setting GDRIVE_API_KEY is strongly recommended."
                )

    except Exception as e:
        print(f"[gdrive_helper ❌] Web scraping fallback error: {e}")
        listing_errors.append(f"{parent_subpath or '(root)'}: web fallback failed ({e})")

    return files_result


# 이미지 폴더(화보 등)를 책 한 권으로 등록할 때 쓰는 이미지 확장자 (tools/scanner/tasks.py와 동일).
from utils import media_types as _media_types
GDRIVE_IMAGE_EXTENSIONS = _media_types.IMAGE_EXTENSIONS

# 메타데이터로 쓰는 파일 확장자 — 공유 폴더에서 이것만 로컬 미러로 받아둔다(tools/scanner/tasks.py와 동일).
GDRIVE_META_EXTENSIONS = _media_types.METADATA_EXTENSIONS


def gdrive_meta_mirror_dir(db_type, library_id, folder_id=None):
    """gdrive 링크 카테고리의 메타데이터 로컬 미러 위치 (카테고리 삭제 시 통째로 지운다)."""
    base = os.path.join(MEDIA_SERVER_DIR, 'cache', 'gdrive_meta', f'{db_type}_lib_{library_id}')
    return os.path.join(base, folder_id) if folder_id else base


# 바뀐 메타 파일이 이보다 많으면(첫 스캔 등) 파일별 copyid 대신 rclone sync 한 번으로 받는다.
GDRIVE_META_BULK_THRESHOLD = 100


def drive_modtime_epoch(value):
    """rclone/Drive의 RFC3339 시각('2026-10-02T23:06:06.548Z')을 epoch 초로. 해석 못 하면 None."""
    if not value:
        return None
    from datetime import datetime
    m = re.match(r'^(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})(\.\d+)?(Z|[+-]\d{2}:\d{2})?$', value)
    if not m:
        return None
    frac = (m.group(2) or '.0')[:7]
    tz = m.group(3) or 'Z'
    try:
        return datetime.fromisoformat(m.group(1) + frac + ('+00:00' if tz == 'Z' else tz)).timestamp()
    except ValueError:
        return None


def refresh_gdrive_meta_mirror(remote_name, folder_id, mirror_root, g_files):
    """방금 받은 목록(g_files)의 메타 파일과 로컬 미러를 비교해 바뀐 것만 받는다.

    rclone sync는 원본 트리를 다시 전부 나열해서 재스캔마다 약 170초가 들었다(.21, 3.8만 파일).
    목록에 이미 수정 시각/ID가 있으니 그걸로 비교하고, 바뀐 게 많을 때(첫 스캔)만 sync 한 번,
    적으면 파일 ID로 하나씩 받는다. Drive에서 사라진 메타 파일은 로컬 미러에서만 지운다.
    반환: (받은 수, 실패 수, 방식 문자열)."""
    from utils.rclone_gdrive_copy import rclone_download_file_by_id, rclone_sync_metadata_mirror
    wanted = {}
    root_real = os.path.realpath(mirror_root)
    for item in g_files:
        name = item.get('name') or ''
        if not name.lower().endswith(GDRIVE_META_EXTENSIONS) or not item.get('id'):
            continue
        rel = os.path.join(item.get('rel_folder') or '', name)
        local = os.path.normpath(os.path.join(mirror_root, rel))
        # 공유 폴더의 이름은 남이 정한다 - '..'·절대경로로 미러 밖에 쓰지 않게 막는다
        if os.path.isabs(rel) or os.path.commonpath([root_real, os.path.realpath(local)]) != root_real:
            print(f"[gdrive_helper ⚠️] Skipped metadata outside mirror: {rel!r}")
            continue
        wanted[local] = item

    if os.path.isdir(mirror_root):
        for dirpath, _dirs, files in os.walk(mirror_root):
            for f in files:
                local = os.path.normpath(os.path.join(dirpath, f))
                if local not in wanted:
                    try:
                        os.remove(local)
                    except OSError:
                        pass

    changed = []
    for local, item in wanted.items():
        remote_mtime = drive_modtime_epoch(item.get('modifiedTime'))
        try:
            if remote_mtime is not None and abs(os.path.getmtime(local) - remote_mtime) < 2:
                continue
        except OSError:
            pass
        changed.append((local, item, remote_mtime))

    if not changed:
        return 0, 0, 'unchanged'
    if len(changed) > GDRIVE_META_BULK_THRESHOLD:
        ok, err_tail = rclone_sync_metadata_mirror(remote_name, folder_id, mirror_root,
                                                   [f"*{ext}" for ext in GDRIVE_META_EXTENSIONS])
        return len(changed), 0 if ok else 1, 'bulk sync' + ('' if ok else f' ({err_tail})')

    failed = 0
    for local, item, remote_mtime in changed:
        try:
            rclone_download_file_by_id(remote_name, item['id'], local)
            if remote_mtime is not None:
                # 같은 이름 중복 파일 등으로 시각이 어긋나도 다음 스캔에서 또 받지 않게 목록 기준으로 맞춘다.
                os.utime(local, (remote_mtime, remote_mtime))
        except Exception as e:
            failed += 1
            print(f"[gdrive_helper ⚠️] Metadata download failed: {local} - {e}")
    return len(changed) - failed, failed, 'per-file copyid'


def fetch_gdrive_folder_files_via_rclone(remote_name, folder_id_or_url, extensions=None):
    """카테고리에 연결된 로그인 리모트로 공유 폴더 전체를 한 번에 나열해, fetch_gdrive_folder_files()와
    같은 항목 형태({id, name, size, modifiedTime, rel_folder})로 돌려준다. 이미지 파일도 포함하며(이미지
    폴더 책), 각 항목의 folder_id에 그 파일이 든 폴더의 Drive ID를 넣는다. 실패하면 예외를 그대로 올린다
    (부분 목록으로 삭제 동기화가 돌면 안 되므로 호출자가 순회 오류로 처리).
    extensions: 남길 확장자(기본은 도서용 SUPPORTED_EXTENSIONS + 이미지, 영상 스캐너는 영상·메타·이미지)."""
    keep_extensions = tuple(extensions) if extensions else SUPPORTED_EXTENSIONS + GDRIVE_IMAGE_EXTENSIONS
    folder_id = extract_gdrive_folder_id(folder_id_or_url)
    if not folder_id:
        raise ValueError(f'Could not extract a valid folder ID: {folder_id_or_url}')
    from utils.rclone_gdrive_copy import rclone_list_shared_folder
    entries = rclone_list_shared_folder(remote_name, folder_id)
    folder_ids = {'': folder_id}
    for e in entries:
        if e.get('IsDir'):
            folder_ids[e.get('Path') or ''] = e.get('ID')

    # 같은 폴더에 같은 이름이 여럿이면(공유자 쪽 중복 업로드) 가장 최근 것 하나만 쓴다.
    by_path = {}
    for e in entries:
        if e.get('IsDir'):
            continue
        path = e.get('Path') or ''
        name = e.get('Name') or os.path.basename(path)
        if not name.lower().endswith(keep_extensions):
            continue
        prev = by_path.get(path)
        if prev and (prev.get('ModTime') or '') >= (e.get('ModTime') or ''):
            continue
        by_path[path] = e

    files_result = []
    for path, e in by_path.items():
        files_result.append({
            'id': e.get('ID'),
            'name': e.get('Name') or os.path.basename(path),
            'size': e.get('Size') or 0,
            'modifiedTime': e.get('ModTime') or '',
            'rel_folder': os.path.dirname(path),
            'folder_id': folder_ids.get(os.path.dirname(path)),
        })
    print(f"[gdrive_helper] ✅ Listed {len(files_result)} files via rclone remote '{remote_name}' "
          f"({len(entries)} entries incl. folders, folder_id={folder_id})")
    return files_result


# 가상 경로(gdrive://folder_id/rel/path/filename)에는 실제 Drive 파일 바이트를 받아올 때
# 필요한 file_id가 들어있지 않다 (파일명만으로는 재검색이 필요해 비쌈). 등록 시점에 이미
# 알고 있는 file_id를 경로 끝에 얹어 저장해두면, 나중에 다시 목록을 조회하지 않고도
# 바로 다운로드할 수 있다. 파일명(및 그로부터 파생되는 제목/확장자 판별)은 별도의 원본
# filename 변수를 그대로 쓰는 다른 코드 경로들과 완전히 분리되어 있어, 이 마커가 화면
# 제목이나 확장자 판별에는 영향을 주지 않는다 (books.title은 file_path가 아니라 그
# 원본 filename에서만 파생됨 — tools/scanner/db_writer.py의 insert_new_book_v2 참조).
GDRIVE_FILE_ID_MARKER = '?gid='


def encode_gdrive_file_id(path, file_id):
    """가상 경로 끝에 실제 Drive file_id를 얹어 인코딩한다. file_id가 없으면 원본 그대로 반환."""
    if not file_id or not path:
        return path
    return f"{path}{GDRIVE_FILE_ID_MARKER}{file_id}"


def split_gdrive_file_id(path):
    """encode_gdrive_file_id()로 인코딩된 경로를 (원래 경로, file_id)로 분리한다.
    마커가 없으면 (path, None)을 반환한다."""
    if not path or GDRIVE_FILE_ID_MARKER not in path:
        return path, None
    base, _, file_id = str(path).rpartition(GDRIVE_FILE_ID_MARKER)
    return base, (file_id or None)


def download_gdrive_file(file_id, dest_path, timeout=60, errors=None):
    """Google Drive 파일 하나를 file_id로 내려받아 dest_path에 저장한다 (성공 시 True).

    API 키가 있으면 files.get?alt=media로 바로 받고, 없으면 공개 다운로드 엔드포인트를
    쓰되 대용량 파일에서 뜨는 "바이러스 검사 확인" 경고 페이지(confirm 토큰 필요)를 처리한다.
    임시 파일에 받은 뒤 원자적으로 rename하여, 다운로드 도중 실패해도 손상된 파일이
    캐시에 남지 않게 한다.
    errors: 리스트를 주면 실패 사유(HTTP 오류면 응답 본문 앞부분 포함)를 문자열로 담아 준다.
    """
    from dotenv import load_dotenv
    load_dotenv(os.path.join(MEDIA_SERVER_DIR, '.env'))
    api_key = os.getenv('GDRIVE_API_KEY') or os.getenv('GOOGLE_API_KEY')

    tmp_path = dest_path + '.tmp'
    os.makedirs(os.path.dirname(dest_path), exist_ok=True)

    try:
        if api_key:
            url = f"https://www.googleapis.com/drive/v3/files/{urllib.parse.quote(file_id)}?alt=media&supportsAllDrives=true&key={api_key}"
            req = urllib.request.Request(url)
            with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp_path, 'wb') as out:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    out.write(chunk)
        else:
            session_cookie = None
            confirm_token = None
            url = f"https://drive.google.com/uc?export=download&id={urllib.parse.quote(file_id)}"

            for _attempt in range(2):
                req = urllib.request.Request(url, headers={
                    'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36'
                })
                if session_cookie:
                    req.add_header('Cookie', session_cookie)

                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    content_type = resp.headers.get('Content-Type', '')
                    if 'text/html' in content_type and confirm_token is None:
                        # 대용량 파일: urllib이 uc?export=download의 303 리다이렉트를 자동으로
                        # 따라가 drive.usercontent.google.com/download의 "바이러스 검사 불가"
                        # 확인 페이지에 도착한다. 이 페이지는 예전처럼 URL에 confirm=xxx가
                        # 붙어있는 게 아니라, <form>의 숨겨진 input(confirm/uuid)에 값이 있고
                        # 그 값들을 그대로 GET 쿼리로 재요청해야 실제 바이트가 내려온다.
                        html = resp.read().decode('utf-8', errors='ignore')
                        confirm_m = re.search(r'name="confirm"\s+value="([^"]*)"', html)
                        uuid_m = re.search(r'name="uuid"\s+value="([^"]*)"', html)
                        if not confirm_m or not uuid_m:
                            print(f"[gdrive_helper ❌] confirm/uuid token not found on the download confirmation page: file_id={file_id}")
                            return False
                        confirm_token = confirm_m.group(1)
                        uuid_token = uuid_m.group(1)
                        session_cookie = resp.headers.get('Set-Cookie')
                        url = (
                            "https://drive.usercontent.google.com/download"
                            f"?id={urllib.parse.quote(file_id)}&export=download"
                            f"&confirm={urllib.parse.quote(confirm_token)}&uuid={urllib.parse.quote(uuid_token)}"
                        )
                        continue

                    with open(tmp_path, 'wb') as out:
                        while True:
                            chunk = resp.read(1024 * 1024)
                            if not chunk:
                                break
                            out.write(chunk)
                    break
            else:
                return False

        if os.path.exists(dest_path):
            os.remove(dest_path)
        os.rename(tmp_path, dest_path)
        return True
    except Exception as e:
        detail = str(e)
        if isinstance(e, urllib.error.HTTPError):
            # 403은 사유(한도 초과/자동 요청 차단/권한 없음)가 응답 본문에만 있다.
            try:
                body = ' '.join(e.read(4000).decode('utf-8', 'replace').split())
                if api_key:
                    body = body.replace(api_key, '***')
                detail = f"{detail} | {body[:600]}"
            except Exception:
                pass
        print(f"[gdrive_helper ❌] File download failed (file_id={file_id}): {detail}")
        if errors is not None:
            errors.append(detail)
        if os.path.exists(tmp_path):
            try:
                os.remove(tmp_path)
            except Exception:
                pass
        return False


def _gdrive_range_get(file_id, start=None, end=None, suffix=None, timeout=10, max_attempts=3):
    """Drive의 alt=media 다운로드 엔드포인트에 HTTP Range 요청을 보내 파일 일부만 받아온다.
    (start,end) 또는 suffix(끝에서 N바이트) 중 하나를 지정한다. (bytes, total_size)를 반환하며,
    total_size는 응답의 Content-Range 헤더에서 파싱한다(별도 메타데이터 조회 불필요 — 실측 검증됨).
    GDRIVE_API_KEY/GOOGLE_API_KEY가 없으면 지원하지 않는다(공개 uc?export=download 경로는
    Range를 신뢰할 수 있게 지원하지 않아 이 기능에서는 API 키 방식만 사용한다).

    네트워크 순단/지연 시 무한정 매달리지 않도록 요청당 타임아웃을 짧게(기본 10초) 잡고,
    타임아웃/연결 오류/일시적 차단(403/429/5xx) 모두 최대 max_attempts번까지 폐기 후 재시도한다.
    전부 실패하면 예외를 그대로 던져 호출자가 폴백(전체 다운로드 등)으로 넘어가게 한다."""
    from dotenv import load_dotenv
    load_dotenv(os.path.join(MEDIA_SERVER_DIR, '.env'))
    api_key = os.getenv('GDRIVE_API_KEY') or os.getenv('GOOGLE_API_KEY')
    if not api_key:
        raise ValueError('GDRIVE_API_KEY가 설정되어 있지 않아 Range 부분 다운로드를 사용할 수 없습니다.')

    range_header = f"bytes=-{suffix}" if suffix is not None else f"bytes={start}-{end}"
    url = f"https://www.googleapis.com/drive/v3/files/{urllib.parse.quote(file_id)}?alt=media&supportsAllDrives=true&key={api_key}"

    last_error = None
    for attempt in range(max_attempts):
        req = urllib.request.Request(url, headers={
            'Range': range_header,
            # 짧은 시간에 Range 요청이 몰리면(대량 스캔, 빠른 페이지 넘김 등) Google이
            # "automated queries" 403으로 일시 차단하는 것이 실측 확인됨 — 표준 브라우저 UA로
            # 봇처럼 보일 가능성을 낮춘다.
            'User-Agent': 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/120.0.0.0 Safari/537.36',
        })
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = resp.read()
                content_range = resp.headers.get('Content-Range', '')
                if '/' not in content_range:
                    raise ValueError(f'Drive 응답에 Content-Range가 없습니다 (Range 미지원 가능성): {content_range!r}')
                total_size = int(content_range.rsplit('/', 1)[-1])
                return data, total_size
        except urllib.error.HTTPError as e:
            last_error = e
            if e.code in (403, 429) or e.code >= 500:
                if attempt < max_attempts - 1:
                    import time
                    time.sleep(min(2 ** attempt, 5))
                    continue
            raise
        except (TimeoutError, urllib.error.URLError, ConnectionError, OSError) as e:
            # 소켓 타임아웃(순단/지연)·연결 리셋 등 — 요청을 폐기하고 짧게 대기 후 재시도.
            last_error = e
            print(f"[gdrive_helper] ⚠️ Range request failed (attempt {attempt + 1}/{max_attempts}), discarding and retrying: {e}")
            if attempt < max_attempts - 1:
                import time
                time.sleep(1)
                continue
            raise
    raise last_error


def fetch_gdrive_zip_offsets(file_id, initial_tail=65536, max_tail=8 * 1024 * 1024):
    """gdrive 파일 전체를 받지 않고, 끝부분(ZIP central directory)만 Range로 받아서
    페이지 오프셋 메타데이터를 계산한다. central directory가 initial_tail보다 크면
    (매우 많은 페이지 수 등) BadZipFile이 나므로 4배씩 늘려가며 재시도한다.
    반환값은 (offsets_data, total_size) — offsets_data는 tools/scanner/offset.py의
    collect_zip_offsets_data()와 동일한 튜플 형식이라 그대로 book_offsets에 저장 가능하다."""
    import io
    import zipfile
    from tools.scanner.offset import _offsets_from_zipfile, resolve_data_offset_from_header_bytes

    tail_size = initial_tail
    while tail_size <= max_tail:
        tail_bytes, total_size = _gdrive_range_get(file_id, suffix=tail_size)
        buf = io.BytesIO()
        padding = max(0, total_size - len(tail_bytes))
        buf.write(b'\x00' * padding)
        buf.write(tail_bytes)
        buf.seek(0)
        try:
            with zipfile.ZipFile(buf) as zf:
                rows = _offsets_from_zipfile(zf)
                # 이미지 자체는 보통 파일 앞~중간에 있어 로컬 헤더가 tail 버퍼 밖인 경우가
                # 대부분이지만, tail 버퍼 범위 안(= padding 이후)에 걸리는 항목은 추가 요청
                # 없이(이미 받아둔 바이트 그대로) data_offset을 검증해 채울 수 있다. 범위 밖은
                # None으로 남겨 서빙 시점에 기존 2-왕복 헤더 프로브로 안전하게 폴백시킨다.
                buf_bytes = buf.getvalue()
                out = []
                for page_idx, filename, header_offset, compress_size, file_size, compress_type in rows:
                    data_offset = None
                    if header_offset >= padding:
                        data_offset = resolve_data_offset_from_header_bytes(
                            header_offset, buf_bytes[header_offset:header_offset + 30]
                        )
                    out.append((page_idx, filename, header_offset, compress_size, file_size, compress_type, data_offset))
                return out, total_size
        except zipfile.BadZipFile:
            tail_size *= 4
            continue
    print(f"[gdrive_helper ⚠️] Offset computation failed: the central directory exceeds the maximum tail size ({max_tail} bytes): file_id={file_id}")
    return [], 0


def fetch_gdrive_page_bytes(file_id, header_offset, compress_size, data_offset=None):
    """book_offsets에 저장된 오프셋으로, 파일 전체를 받지 않고 페이지 하나의 압축된
    원본 바이트만 Range로 받아온다. 압축 해제는 호출자(stream_page_service.py)가
    기존 로컬 경로와 동일한 로직(compress_type 기준)으로 처리한다.

    data_offset이 스캔 시점에 미리 검증되어 넘어오면(book_offsets.data_offset) 헤더
    프로브 왕복을 완전히 스킵하고 데이터 Range 요청 1번으로 끝낸다. data_offset이 없거나
    (구형 스캔 데이터, 스캔 시 계산 실패) 그 위치로 받은 데이터가 유효하지 않으면 기존
    2-왕복(헤더 프로브 → 데이터) 방식으로 안전하게 폴백한다."""
    if data_offset is not None:
        page_bytes, _ = _gdrive_range_get(file_id, start=data_offset, end=data_offset + compress_size - 1)
        if len(page_bytes) == compress_size:
            return page_bytes
        print(f"[gdrive_helper ⚠️] Byte length received with the precomputed data_offset ({data_offset}) does not match; falling back to a header probe (offset={header_offset})")

    import struct

    # 로컬 파일 헤더(고정 30바이트) + 파일명/추가필드 길이를 안전하게 커버하도록 256바이트 프로브
    probe, _ = _gdrive_range_get(file_id, start=header_offset, end=header_offset + 255)
    sig, ver, flags, method, mtime, mdate, crc, csize, usize, fname_len, extra_len = struct.unpack('<4sHHHHHLLLHH', probe[:30])
    if sig != b'PK\x03\x04':
        raise ValueError(f'로컬 파일 헤더 시그니처가 올바르지 않습니다 (offset={header_offset})')

    resolved_data_offset = header_offset + 30 + fname_len + extra_len
    page_bytes, _ = _gdrive_range_get(file_id, start=resolved_data_offset, end=resolved_data_offset + compress_size - 1)
    return page_bytes


def resolve_gdrive_local_path(virtual_path, errors=None):
    """gdrive:// 가상 경로를 실제 로컬 캐시 파일 경로로 해석한다.

    이미 로컬에 캐시돼 있으면 즉시 그 경로를 반환하고, 없으면 Drive에서 동기적으로
    받아온 뒤 캐시 경로를 반환한다 (첫 접근만 다운로드 비용을 치르고, 이후는 로컬
    캐시를 그대로 재사용). gdrive 가상 경로가 아니면 원본을 그대로 반환한다.
    """
    if not is_gdrive_url(virtual_path):
        return virtual_path

    base_path, file_id = split_gdrive_file_id(virtual_path)
    if not file_id:
        print(f"[gdrive_helper ⚠️] Cannot resolve a virtual path without a file_id: {virtual_path}")
        return virtual_path

    from api.cache import disk_cache_manager
    # base_path(마커 제거된 경로)로 해시/확장자를 계산한다 — 전체 virtual_path를 쓰면
    # get_local_path()의 os.path.splitext()가 "?gid=..." 뒷부분까지 확장자로 잘못
    # 잡아 Windows에서 유효하지 않은 파일명(?  포함)이 만들어진다.
    local_path = disk_cache_manager.get_local_path(base_path)
    done_file = local_path + '.done'

    if os.path.exists(local_path) and os.path.exists(done_file):
        disk_cache_manager.update_access(local_path)
        return local_path

    print(f"[gdrive_helper] ⬇️ Remote file not cached, starting synchronous download: {os.path.basename(base_path)} (id={file_id})")
    disk_cache_manager.clean_up_if_needed()
    ok = download_gdrive_file(file_id, local_path, errors=errors)
    if not ok:
        return virtual_path

    with open(done_file, 'w') as f:
        f.write('done')
    disk_cache_manager.update_access(local_path)
    print(f"[gdrive_helper] ✅ Remote file cached: {os.path.basename(base_path)}")
    return local_path


def is_gdrive_url(path):
    """
    주어진 경로가 구글 드라이브 웹 공유 URL(https://drive.google.com/...)이거나 gdrive:// 경로인지 판별합니다.
    """
    if not path:
        return False
    path_str = str(path).strip()
    # canonical_path()/join_canonical()가 "gdrive://id/..."를 os.path.normpath로 정규화하면서
    # 이중 슬래시가 "gdrive:/id/..."(단일 슬래시)로 접히므로, DB에 실제 저장되는 book.file_path는
    # 항상 이 형태다. 'gdrive://'만 검사하면 저장된 경로를 원격으로 인식하지 못해
    # is_remote_path()가 False를 반환하고 로컬 파일처럼 취급되어 열기가 조용히 실패한다.
    return path_str.startswith(('http://', 'https://', 'gdrive://', 'gdrive:')) or 'drive.google.com' in path_str


def has_gdrive_share_line(physical_path_text):
    """카테고리 physical_path(여러 줄 텍스트)에 구글 드라이브 공유 링크가 한 줄이라도
    있는지 판별한다. 로컬 경로와 공유 링크가 섞인 카테고리도 정확히 감지하기 위해
    is_gdrive_url()을 줄 단위로 적용한다 (전체 문자열에 startswith만 적용하면 첫 줄이
    아닌 다른 줄의 링크를 놓친다)."""
    if not physical_path_text:
        return False
    lines = str(physical_path_text).replace('\r', '').split('\n')
    return any(is_gdrive_url(line.strip()) for line in lines if line.strip())


def is_remote_path(path):
    """
    주어진 경로가 원격 마운트(VFS, rclone, 네트워크 드라이브 등)인지 자동으로 판별합니다.
    """
    if not path:
        return False
        
    if is_gdrive_url(path):
        return True
        
    path = os.path.abspath(path)
    system = platform.system().lower()
    
    # 1. Windows 환경 판별
    if system == 'windows':
        try:
            import ctypes
            # 드라이브 문자 추출 (예: 'C:')
            drive = os.path.splitdrive(path)[0]
            if drive and len(drive) >= 2 and drive[1] == ':':
                drive_root = drive + "\\"
                # GetDriveTypeW 호출
                # 4 = DRIVE_REMOTE (네트워크 드라이브)
                drive_type = ctypes.windll.kernel32.GetDriveTypeW(drive_root)
                if drive_type == 4: # DRIVE_REMOTE
                    return True
        except Exception as e:
            print(f"[is_remote_path] Windows drive type check failed: {e}")
            
    # 2. Linux / Unix 환경 판별
    elif system in ('linux', 'darwin'):
        try:
            remote_mount = _find_best_remote_mount_point(path)
            if remote_mount:
                return True
        except Exception as e:
            print(f"[is_remote_path] Linux mounts check failed: {e}")

    # 3. 공통 문자열 패턴 폴백 (예: 마운트 경로 관례 기반)
    # 사용자가 명시적으로 경로명에 클라우드 마운트 지점을 명시한 경우
    path_lower = path.lower()
    remote_keywords = ('gdrive', 'rclone', 'vfs', 'google_drive', 'onedrive', 'sharepoint', 'nas_share', 'webdav')
    if any(keyword in path_lower for keyword in remote_keywords):
        return True

    return False


def is_rclone_vfs_path(path):
    """
    Return True only for paths that are likely backed by rclone VFS/RC refresh.
    SMB/CIFS/NFS/NAS mounts are remote, but they are not valid rclone RC refresh targets.
    """
    if not path:
        return False

    if is_gdrive_url(path):
        return False

    path = os.path.abspath(path)
    system = platform.system().lower()

    if system in ('linux', 'darwin'):
        try:
            if _find_best_rclone_mount_point(path):
                return True
        except Exception as e:
            print(f"[is_rclone_vfs_path] Linux mounts check failed: {e}")

    path_lower = path.lower()
    rclone_keywords = ('gdrive', 'rclone', 'vfs', 'google_drive', 'onedrive', 'sharepoint', 'webdav')
    return any(keyword in path_lower for keyword in rclone_keywords)

def get_rclone_relative_path(path):
    """
    로컬 물리 경로(절대 경로)를 rclone이 내부적으로 인지하는 
    VFS 마운트 기준의 가상 상대 경로로 파싱해 줍니다.
    """
    if not path:
        return ""
        
    path = os.path.abspath(path)
    system = platform.system().lower()
    
    # 1. Windows: G:\Library\Fantasy -> Library/Fantasy
    if system == 'windows':
        drive, rest = os.path.splitdrive(path)
        relative = rest.strip("\\/").replace("\\", "/")
        return relative
        
    # 2. Linux/Unix: /mnt/gdrive/Library/Fantasy -> Library/Fantasy
    elif system in ('linux', 'darwin'):
        try:
            # rclone 위에 mergerfs 등을 얹으면 컨테이너 안에서는 fuse.rclone이 보이지 않는다.
            # 그때는 다른 원격/FUSE 마운트 지점을 기준으로 삼는다 (새로고침 대상 여부는 is_rclone_vfs_path가 따로 가린다).
            mount_point = _find_best_rclone_mount_point(path) or _find_best_remote_mount_point(path)
        except Exception as e:
            print(f"[get_rclone_relative_path] Failed to parse Linux mounts: {e}")
            mount_point = ''
            
        if mount_point:
            try:
                relative = os.path.relpath(path, mount_point)
            except Exception:
                relative = path[len(mount_point):].strip("\\/")
            if relative in ('.', ''):
                return '.'
            return relative.replace("\\", "/")
            
        # 3. 폴백: 마운트 포인트를 찾지 못한 경우 관례적 걷어내기
        parts = [p for p in path.split(os.sep) if p]
        if len(parts) > 2 and parts[0] in ('mnt', 'media', 'srv'):
            return "/".join(parts[2:])
            
    # 기본 폴백: 앞의 드라이브 문자나 첫 디렉토리를 날린 상대 경로 반환
    parts = [p for p in path.split(os.sep) if p]
    if len(parts) > 1:
        return "/".join(parts[1:])
        
    return path


def get_rclone_refresh_dirs(path):
    """
    Build ordered candidate directories for rclone rc vfs/refresh.
    This improves compatibility when a remote is mounted at root vs specific subfolder.
    """
    rel = get_rclone_relative_path(path)
    candidates = []

    def _push(value):
        value = '' if value is None else str(value)
        if value not in candidates:
            candidates.append(value)

    if rel:
        _push(rel)

    if rel in ('.', ''):
        _push('')
    elif '/' in rel:
        # Fallback for cases where mountpoint detection includes one extra prefix segment.
        _push(rel.split('/')[-1])

    # Last-resort root refresh for mount-root scoped remotes.
    _push('.')

    return candidates
