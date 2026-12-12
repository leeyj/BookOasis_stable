# -*- coding: utf-8 -*-
"""Which categories an OPDS feed viewer may see in lists (SQLite/MariaDB).

viewer (built by api.opds_common.permissions.feed_viewer):
  None                      -> no limit (callers that predate viewer scoping)
  {'role': 'admin', ...}    -> no limit
  {'user_id', 'role'}       -> limited to granted categories

Category rule matches the web list (series_repository._fetch_summary_rows): only categories with a granted
user_category_permissions row are visible. Downloads and page streams are checked again per book.
"""


def allowed_library_ids(cursor, viewer, ph):
    """None = no limit, [] = nothing visible, else the visible library ids."""
    if viewer is None or viewer.get('role') == 'admin':
        return None
    user_id = viewer.get('user_id')
    if not user_id:
        return []
    cursor.execute(
        f"SELECT library_id FROM user_category_permissions WHERE user_id = {ph} AND has_access = 1",
        (int(user_id),)
    )
    return [int(row['library_id']) for row in cursor.fetchall()]


def book_scope(cursor, viewer, ph, alias='b'):
    """(sql, params) to append to a books WHERE, or None when the viewer can see no book at all.
    Static IN list instead of a correlated EXISTS, for the same optimizer reason as the web list."""
    allowed = allowed_library_ids(cursor, viewer, ph)
    if allowed is None:
        return '', []
    if not allowed:
        return None
    return f" AND {alias}.library_id IN ({','.join([ph] * len(allowed))})", list(allowed)
