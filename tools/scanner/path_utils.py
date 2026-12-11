# -*- coding: utf-8 -*-
import os


def canonical_path(path: str) -> str:
    """Return a stable scanner path key using normalized separators."""
    if path is None:
        return ''
    normalized = os.path.normpath(str(path).strip())
    normalized = normalized.replace('\\', '/')
    if len(normalized) > 1 and normalized.endswith('/'):
        normalized = normalized.rstrip('/')
    return normalized


def join_canonical(root: str, *parts: str) -> str:
    return canonical_path(os.path.join(root, *parts))


def library_scan_roots(paths):
    """Category path entries (raw strings, or one newline-separated physical_path) -> canonical roots
    in the same form the scanner stores book paths: Google Drive share links become gdrive:/<folder id>."""
    if isinstance(paths, str):
        paths = paths.replace('\r', '').split('\n')
    from utils.drive_helper import is_gdrive_url, extract_gdrive_folder_id
    roots = []
    for raw in paths or []:
        raw = str(raw or '').strip()
        if not raw:
            continue
        if is_gdrive_url(raw):
            folder_id = extract_gdrive_folder_id(raw)
            if folder_id:
                roots.append(canonical_path(f"gdrive://{folder_id}"))
        else:
            roots.append(canonical_path(raw))
    return roots


def path_under_roots(path, roots):
    """True when path is one of roots or inside one (canonical comparison, Drive file-id suffix ignored)."""
    from utils.drive_helper import split_gdrive_file_id
    p = canonical_path(split_gdrive_file_id(str(path or ''))[0])
    for root in roots or []:
        if not root:
            continue
        if root == '/' or p == root or p.startswith(root + '/'):
            return True
    return False
