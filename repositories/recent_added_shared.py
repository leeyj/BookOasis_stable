# -*- coding: utf-8 -*-
"""Home "recently added" for non-admin users - SQL shared by SQLite/MariaDB (only the placeholder differs).

Why per-category: with `books JOIN user_category_permissions ... ORDER BY created_at DESC LIMIT n`
the planner starts from the permission rows and reads every visible book before sorting
(about 300 ms for 92k books on MariaDB, 2026-12). A plain `library_id IN (...)` is fast or slow
depending on the permission set (MariaDB: 12 ms for all categories, 86 ms for "biggest + a few tiny"
ones, because it walks the created_at index past other categories' newer books).

So each category's newest `limit` books are taken through idx_books_library_created (no sort) and
merged. The union of each category's newest `limit` books always contains the overall newest `limit`
books, so the result is the same as the single query. Only (id, created_at) go through the merge and
the full rows are read back for the final `limit` ids: MariaDB materializes every union branch before
sorting, and carrying all columns there doubled the time (45 ms -> 20 ms for 15 categories).
Measured on .21 MariaDB (92k books): 1.4-20 ms over all permission sets tried.
"""

# SQLite allows at most 500 terms in one compound SELECT. Above this many categories fall back to an
# IN list (slower in some cases, never wrong).
MAX_UNION_CATEGORIES = 200

HOME_RECENT_COLUMNS = (
    "b.id, b.library_id, b.title, b.title_alias, b.series_name, b.series_alias, "
    "b.cover_image, b.cover_updated_at, b.file_format, b.total_pages, b.created_at, "
    "COALESCE(b.metadata_locked, 0) AS metadata_locked"
)


def allowed_library_ids(cursor, ph, user_id):
    cursor.execute(
        f"SELECT DISTINCT library_id FROM user_category_permissions WHERE user_id = {ph} AND has_access = 1",
        (int(user_id),),
    )
    rows = cursor.fetchall()
    ids = []
    for row in rows:
        value = row['library_id'] if hasattr(row, 'keys') else row[0]
        if value is not None:
            ids.append(int(value))
    return sorted(set(ids))


def newest_book_ids_sql(ph, library_ids, limit):
    """(sql, params) yielding (id, created_at) of the newest `limit` active books across `library_ids`."""
    active = "COALESCE(b.is_deleted, 0) = 0"
    order = "ORDER BY b.created_at DESC, b.id DESC"
    if len(library_ids) > MAX_UNION_CATEGORIES:
        marks = ",".join([ph] * len(library_ids))
        sql = f"SELECT b.id, b.created_at FROM books b WHERE {active} AND b.library_id IN ({marks}) {order} LIMIT {ph}"
        return sql, list(library_ids) + [int(limit)]
    parts = []
    params = []
    for i, library_id in enumerate(library_ids):
        parts.append(
            f"SELECT * FROM (SELECT b.id, b.created_at FROM books b WHERE b.library_id = {ph} AND {active} "
            f"{order} LIMIT {ph}) AS per_category_{i}"
        )
        params.extend([int(library_id), int(limit)])
    sql = " UNION ALL ".join(parts) + f" ORDER BY created_at DESC, id DESC LIMIT {ph}"
    params.append(int(limit))
    return sql, params


def newest_books_sql(ph, library_ids, columns, limit):
    """(sql, params): `columns` (a select list over alias `b`) of the newest `limit` active books across
    `library_ids`. Rows come back unordered; order by created_at DESC, id DESC outside."""
    ids_sql, params = newest_book_ids_sql(ph, library_ids, limit)
    return f"SELECT {columns} FROM ({ids_sql}) newest_ids JOIN books b ON b.id = newest_ids.id", params
