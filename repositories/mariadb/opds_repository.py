# -*- coding: utf-8 -*-
"""
opds_repository.py – MariaDB 전용 OPDS 피드 데이터 액세스 레이어
"""
import database
from repositories.opds_viewer_scope import allowed_library_ids, book_scope

def _escape_like(term):
    return str(term).replace('\\', '\\\\').replace('%', '\\%').replace('_', '\\_')

class OpdsRepository:
    @staticmethod
    def get_total_pages(db_type, book_ids):
        """book_id -> total_pages (OPDS-PSE 페이지 스트리밍 링크의 pse:count 용, 한 번의 쿼리)."""
        ids = [int(i) for i in book_ids or [] if i is not None]
        if not ids:
            return {}
        with database.connection(db_type) as conn:
            cursor = conn.cursor()
            cursor.execute(
                f"SELECT id, total_pages FROM books WHERE id IN ({','.join(['%s'] * len(ids))})",
                tuple(ids)
            )
            rows = cursor.fetchall()
        return {int(r['id']): int(r['total_pages'] or 0) for r in rows}

    @staticmethod
    def get_library_list(db_type, viewer=None):
        with database.connection(db_type) as conn:
            cursor = conn.cursor()
            allowed = allowed_library_ids(cursor, viewer, '%s')
            if allowed is not None and not allowed:
                return []
            query = "SELECT id, name FROM libraries WHERE COALESCE(pending_delete, 0) = 0"
            params = []
            if allowed is not None:
                query += f" AND id IN ({','.join(['%s'] * len(allowed))})"
                params = allowed
            cursor.execute(query, tuple(params))
            rows = cursor.fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def get_series_entries(db_type, lib_id, viewer=None):
        """None when the viewer cannot see this category."""
        with database.connection(db_type) as conn:
            cursor = conn.cursor()
            allowed = allowed_library_ids(cursor, viewer, '%s')
            if allowed is not None and int(lib_id) not in allowed:
                return None
            scope_sql, scope_params = book_scope(cursor, viewer, '%s')
            cursor.execute(
                f"""
                SELECT COALESCE(b.series_name, '') AS series_name,
                       MAX(NULLIF(b.cover_image, '')) AS cover_image
                FROM books b
                WHERE b.library_id = %s AND COALESCE(b.is_deleted, 0) = 0{scope_sql}
                GROUP BY COALESCE(b.series_name, '')
                ORDER BY COALESCE(b.series_name, '')
                """,
                tuple([lib_id] + scope_params)
            )
            rows = cursor.fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def _book_where(lib_id, series_name):
        is_all = not lib_id or str(lib_id).lower() in ('all', 'general', 'adult', '0')
        where = "COALESCE(b.is_deleted, 0) = 0"
        params = []
        if not is_all:
            where += " AND b.library_id = %s"
            params.append(lib_id)
        if not series_name or series_name == '__empty_series__':
            where += " AND (b.series_name = '' OR b.series_name IS NULL)"
        else:
            where += " AND b.series_name = %s"
            params.append(series_name)
        return where, params

    @staticmethod
    def get_book_entries_count(db_type, lib_id, series_name, viewer=None):
        with database.connection(db_type) as conn:
            cursor = conn.cursor()
            scope = book_scope(cursor, viewer, '%s')
            if scope is None:
                return 0
            where, params = OpdsRepository._book_where(lib_id, series_name)
            cursor.execute(f"SELECT COUNT(*) AS total FROM books b WHERE {where}{scope[0]}", tuple(params + scope[1]))
            row = cursor.fetchone()
        return row['total'] if row else 0

    @staticmethod
    def get_book_entries(db_type, lib_id, series_name, limit=None, offset=0, viewer=None):
        with database.connection(db_type) as conn:
            cursor = conn.cursor()
            scope = book_scope(cursor, viewer, '%s')
            if scope is None:
                return []
            where, params = OpdsRepository._book_where(lib_id, series_name)
            params = params + scope[1]
            query = f"SELECT b.id, b.title, b.file_path, b.cover_image, b.summary FROM books b WHERE {where}{scope[0]} ORDER BY b.title ASC, b.id ASC "
            if limit is not None:
                query += "LIMIT %s OFFSET %s"
                params.extend([int(limit), int(offset)])

            cursor.execute(query, tuple(params))
            rows = cursor.fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def get_recently_added_entries(db_type, viewer=None):
        with database.connection(db_type) as conn:
            cursor = conn.cursor()
            scope = book_scope(cursor, viewer, '%s')
            if scope is None:
                return []
            cursor.execute(
                f"""
                SELECT b.id, b.title, b.file_path, b.cover_image
                FROM books b
                WHERE COALESCE(b.is_deleted, 0) = 0{scope[0]}
                ORDER BY b.created_at DESC, b.id DESC
                LIMIT 20
                """,
                tuple(scope[1])
            )
            rows = cursor.fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def get_favorite_entries(db_type, user_id, viewer=None):
        with database.connection(db_type) as conn:
            cursor = conn.cursor()
            scope = book_scope(cursor, viewer, '%s')
            if scope is None:
                return []
            cursor.execute(
                f"""
                SELECT 
                    COALESCE(NULLIF(b.series_name, ''), b.title) AS series_group_name,
                    COALESCE(MIN(CASE WHEN b.cover_image IS NOT NULL AND b.cover_image != '' THEN b.id END), MIN(b.id)) AS id,
                    COALESCE(NULLIF(b.series_name, ''), b.title) AS title,
                    COUNT(b.id) AS book_count,
                    MIN(b.file_path) AS file_path,
                    MAX(b.cover_image) AS cover_image
                FROM books b
                JOIN user_favorites uf ON uf.book_id = b.id
                WHERE COALESCE(b.is_deleted, 0) = 0 AND uf.user_id = %s{scope[0]}
                GROUP BY COALESCE(NULLIF(b.series_name, ''), b.title)
                ORDER BY series_group_name ASC
                LIMIT 200
                """,
                tuple([user_id] + scope[1])
            )
            rows = cursor.fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def get_recently_read_entries_all(db_type, limit):
        with database.connection(db_type) as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT b.id, b.title, b.file_path, b.cover_image, p.last_read_at
                FROM user_progress AS p
                JOIN books b ON p.book_id = b.id
                WHERE b.title IS NOT NULL AND b.title != '' AND COALESCE(b.is_deleted, 0) = 0
                ORDER BY p.last_read_at DESC
                LIMIT %s
                """,
                (int(limit),)
            )
            rows = cursor.fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def get_recently_read_entries_by_user(db_type, user_id, limit, viewer=None):
        with database.connection(db_type) as conn:
            cursor = conn.cursor()
            scope = book_scope(cursor, viewer, '%s')
            if scope is None:
                return []
            cursor.execute(
                f"""
                SELECT b.id, b.title, b.file_path, b.cover_image, p.last_read_at
                FROM user_progress AS p
                JOIN books b ON p.book_id = b.id
                WHERE p.user_id = %s
                  AND b.title IS NOT NULL AND b.title != ''
                  AND COALESCE(b.is_deleted, 0) = 0{scope[0]}
                ORDER BY p.last_read_at DESC
                LIMIT %s
                """,
                tuple([user_id] + scope[1] + [int(limit)])
            )
            rows = cursor.fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def search_books_like(db_type, query, limit, offset, user_id=None, role=None, viewer=None):
        terms = [term for term in str(query or '').split() if term][:10]
        if not terms:
            return [], 0

        where = ["COALESCE(b.is_deleted, 0) = 0"]
        params = []
        for term in terms:
            like_query = f"%{_escape_like(term)}%"
            where.append(
                "(COALESCE(b.title, '') LIKE %s "
                "OR COALESCE(b.series_name, '') LIKE %s "
                "OR COALESCE(b.author, '') LIKE %s)"
            )
            params.extend([like_query, like_query, like_query])

        where_sql = ' AND '.join(where)
        conn = database.get_connection(db_type)
        try:
            cursor = conn.cursor()

            if viewer is None and role != 'admin' and user_id is not None:
                viewer = {'user_id': user_id, 'role': role}  # older callers
            scope = book_scope(cursor, viewer, '%s')
            if scope is None:
                return [], 0
            where_sql += scope[0]
            params.extend(scope[1])

            cursor.execute(
                f"SELECT COUNT(*) AS total FROM books b WHERE {where_sql}",
                tuple(params)
            )
            total = cursor.fetchone()['total']

            cursor.execute(
                f"""
                SELECT b.id, b.title, b.series_name, b.author, b.file_path, b.file_format,
                       b.cover_image, b.summary
                FROM books b
                WHERE {where_sql}
                ORDER BY b.title ASC, b.id ASC
                LIMIT %s OFFSET %s
                """,
                tuple(params + [int(limit), int(offset)])
            )
            rows = cursor.fetchall()
            return [dict(row) for row in rows], total
        finally:
            conn.close()

    @staticmethod
    def get_supported_series_names(db_type, clean_names):
        if not clean_names:
            return set()
        with database.connection(db_type) as conn:
            cursor = conn.cursor()
            placeholders = ','.join(['%s'] * len(clean_names))
            query = f"""
                SELECT DISTINCT series_name
                FROM books
                WHERE COALESCE(is_deleted, 0) = 0
                  AND LOWER(COALESCE(file_format, '')) IN ('zip', 'cbz')
                  AND series_name IN ({placeholders})
            """
            cursor.execute(query, tuple(clean_names))
            rows = cursor.fetchall()
        return {row['series_name'] for row in rows}
