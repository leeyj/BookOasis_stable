# -*- coding: utf-8 -*-
"""
audiobook_repository.py – 오디오북(audiobooks, audiobook_tracks, audiobook_progress) 조회/수정 데이터 액세스 레이어
"""
import os
import database


class AudiobookRepository:
    @staticmethod
    def _ensure_track_progress_table(conn):
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS audiobook_track_progress (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                audiobook_id INTEGER REFERENCES audiobooks(id) ON DELETE CASCADE,
                track_id INTEGER REFERENCES audiobook_tracks(id) ON DELETE CASCADE,
                user_id INTEGER NOT NULL DEFAULT 1,
                current_time REAL DEFAULT 0.0,
                progress_pct REAL DEFAULT 0.0,
                is_completed INTEGER DEFAULT 0,
                updated_at DATETIME DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(audiobook_id, track_id, user_id)
            )
        """)
        cursor.execute(
            "CREATE INDEX IF NOT EXISTS idx_audiobook_track_progress_lookup "
            "ON audiobook_track_progress(audiobook_id, user_id, track_id)"
        )

    @staticmethod
    def get_audiobook_by_id(audiobook_id):
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM audiobooks WHERE id = ? AND COALESCE(is_deleted, 0) = 0",
                (int(audiobook_id),)
            )
            row = cursor.fetchone()
        return dict(row) if row else None

    @staticmethod
    def get_audiobook_by_series_or_folder_name(series_name):
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM audiobooks WHERE (title = ? OR folder_name = ?) AND COALESCE(is_deleted, 0) = 0",
                (series_name, series_name)
            )
            row = cursor.fetchone()
        return dict(row) if row else None

    @staticmethod
    def get_first_audiobook():
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM audiobooks WHERE COALESCE(is_deleted, 0) = 0 ORDER BY id ASC LIMIT 1"
            )
            row = cursor.fetchone()
        return dict(row) if row else None

    @staticmethod
    def update_favorite(audiobook_id, is_favorite):
        """오디오북 즐겨찾기 상태 갱신"""
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            cursor.execute(
                "UPDATE audiobooks SET is_favorite = ? WHERE id = ?",
                (1 if is_favorite else 0, audiobook_id)
            )
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    @staticmethod
    def get_all_authors_with_ids():
        """작가별 모음(정규화 매칭) 일괄 즐겨찾기를 위해 전체 오디오북의 id/author만 가져온다."""
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT id, author FROM audiobooks WHERE COALESCE(is_deleted, 0) = 0 AND COALESCE(author, '') != ''"
            )
            rows = cursor.fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def update_favorites_bulk(audiobook_ids, is_favorite):
        """오디오북 id 목록에 대한 즐겨찾기 상태 일괄 갱신 (작가별 모음 카드 즐겨찾기용).
        audiobooks.is_favorite은 사용자별이 아니라 엔티티 단일 컬럼이라 user_id가 필요 없다."""
        if not audiobook_ids:
            return True
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            placeholders = ','.join('?' for _ in audiobook_ids)
            cursor.execute(
                f"UPDATE audiobooks SET is_favorite = ? WHERE id IN ({placeholders})",
                [1 if is_favorite else 0] + list(audiobook_ids)
            )
            conn.commit()
            return True
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    @staticmethod
    def get_audiobook_progress(audiobook_id, user_id):
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM audiobook_progress WHERE audiobook_id = ? AND user_id = ?",
                (audiobook_id, user_id)
            )
            row = cursor.fetchone()
        return dict(row) if row else None

    @staticmethod
    def get_audiobook_tracks(audiobook_id):
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM audiobook_tracks WHERE audiobook_id = ? ORDER BY track_number ASC",
                (audiobook_id,)
            )
            rows = cursor.fetchall()
        return [dict(row) for row in rows]

    @staticmethod
    def get_audiobook_track_progress(audiobook_id, user_id):
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            AudiobookRepository._ensure_track_progress_table(conn)
            cursor.execute("""
                SELECT track_id, current_time, progress_pct, is_completed
                FROM audiobook_track_progress
                WHERE audiobook_id = ? AND user_id = ?
            """, (audiobook_id, user_id))
            return {int(row['track_id']): dict(row) for row in cursor.fetchall()}
        except Exception:
            return {}
        finally:
            conn.close()

    @staticmethod
    def update_media_detail(series_name, author, web_id, publisher, summary, poster=None, audiobook_id=None):
        """상세 화면 수동 수정. audiobook_id가 있으면 그 책 하나만(없으면 예전처럼 제목/폴더명이 같은 책들),
        poster가 있으면 표지도 바꾸고, 다음 재스캔이 덮어쓰지 않게 metadata_locked=1로 잠근다."""
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            sets = "author = ?, web_id = ?, publisher = ?, description = ?, metadata_locked = 1, updated_at = CURRENT_TIMESTAMP"
            params = [author, web_id, publisher, summary]
            if poster:
                sets += ", poster = ?"
                params.append(poster)
            if audiobook_id:
                where = "id = ?"
                params.append(int(audiobook_id))
            else:
                where = "title = ? OR folder_name = ?"
                params.extend([series_name, series_name])
            cursor.execute(f"UPDATE audiobooks SET {sets} WHERE {where}", tuple(params))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    @staticmethod
    def unlock_metadata(audiobook_id):
        """수동 수정 잠금 해제 - 다음 재스캔부터 metadata.json/폴더 정보로 다시 채운다."""
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            cursor.execute("UPDATE audiobooks SET metadata_locked = 0 WHERE id = ? AND COALESCE(metadata_locked, 0) = 1", (int(audiobook_id),))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    @staticmethod
    def get_track_by_id_and_audiobook_id(track_id, audiobook_id):
        """특정 트랙 ID 및 오디오북 ID 매칭 조회"""
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            cursor.execute(
                "SELECT * FROM audiobook_tracks WHERE id = ? AND audiobook_id = ?",
                (track_id, audiobook_id)
            )
            row = cursor.fetchone()
        return dict(row) if row else None

    @staticmethod
    def save_audiobook_progress(audiobook_id, user_id, current_track_id, current_time, total_pct, playback_rate, is_completed):
        """오디오북 재생 진행률 업서트
        - SQLite: INSERT OR REPLACE (database._convert_sql 미적용)
        - MariaDB: _convert_sql이 INSERT OR REPLACE → REPLACE INTO, current_time → `current_time` 자동 변환
        """
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            cursor.execute("""
                INSERT OR REPLACE INTO audiobook_progress (
                    audiobook_id, user_id, current_track_id, current_time, total_progress_pct, playback_rate, is_completed, last_listened_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """, (audiobook_id, user_id, current_track_id, current_time, total_pct, playback_rate, is_completed))
            conn.commit()
            return True
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    @staticmethod
    def save_audiobook_track_progress(audiobook_id, user_id, track_id, current_time, progress_pct, is_completed):
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            AudiobookRepository._ensure_track_progress_table(conn)
            cursor.execute("""
                INSERT OR REPLACE INTO audiobook_track_progress (
                    audiobook_id, track_id, user_id, current_time, progress_pct, is_completed, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """, (audiobook_id, track_id, user_id, current_time, progress_pct, is_completed))
            conn.commit()
            return True
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    @staticmethod
    def mark_audiobook_tracks_completed(audiobook_id, user_id, tracks):
        if not tracks:
            return 0
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            AudiobookRepository._ensure_track_progress_table(conn)
            values = [
                (audiobook_id, int(track['id']), user_id, float(track.get('duration') or 0.0), 100.0, 1)
                for track in tracks
            ]
            cursor.executemany("""
                INSERT OR REPLACE INTO audiobook_track_progress (
                    audiobook_id, track_id, user_id, current_time, progress_pct, is_completed, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)
            """, values)
            conn.commit()
            return len(values)
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()


    @staticmethod
    def get_folder_paths(library_id=None):
        """저장된 오디오북 폴더 경로 목록 조회"""
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            if library_id is not None:
                cursor.execute("SELECT folder_path FROM audiobooks WHERE library_id = ?", (library_id,))
            else:
                cursor.execute("SELECT folder_path FROM audiobooks")
            rows = cursor.fetchall()
        return [r['folder_path'] for r in rows if r and r['folder_path']]

    @staticmethod
    def _has_file_mtime_column(cursor):
        try:
            cursor.execute("PRAGMA table_info(audiobook_tracks)")
            cols = {str(c['name']).lower() for c in cursor.fetchall()}
            return 'file_mtime' in cols
        except Exception:
            return False

    @staticmethod
    def save_audiobook_scan(folder_path, library_id, meta, tracks):
        """오디오북 폴더 스캔 결과(메타 + 트랙 목록)를 신규/변경분만 DB에 반영.

        Returns dict: {audiobook_id, is_new, meta_updated, track_inserts, track_updates, track_deletes}
        """
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            has_file_mtime_col = AudiobookRepository._has_file_mtime_column(cursor)

            cursor.execute(
                """
                SELECT id, library_id, title, web_id, author, publisher, code, poster,
                       premiered, ratings, author_intro, description,
                       folder_name, total_duration, total_tracks, file_type,
                       COALESCE(metadata_locked, 0) AS metadata_locked, COALESCE(is_deleted, 0) AS is_deleted
                FROM audiobooks
                WHERE folder_path = ?
                """,
                (folder_path,)
            )
            row = cursor.fetchone()

            existing_tracks_full = {}
            if row:
                audiobook_id = row['id']
                track_select_sql = (
                    "SELECT id, track_number, track_code, filename, file_path, file_mtime, file_size, duration, format "
                    "FROM audiobook_tracks WHERE audiobook_id = ?"
                    if has_file_mtime_col else
                    "SELECT id, track_number, track_code, filename, file_path, 0.0 AS file_mtime, file_size, duration, format "
                    "FROM audiobook_tracks WHERE audiobook_id = ?"
                )
                cursor.execute(track_select_sql, (audiobook_id,))
                for r in cursor.fetchall():
                    if not r or not r['file_path']:
                        continue
                    key = os.path.normpath(str(r['file_path']))
                    existing_tracks_full[key] = {
                        'id': int(r['id']),
                        'track_number': int(r['track_number'] or 0),
                        'track_code': str(r['track_code'] or ''),
                        'filename': str(r['filename'] or ''),
                        'file_path': key,
                        'file_mtime': float(r['file_mtime'] or 0.0),
                        'file_size': int(r['file_size'] or 0),
                        'duration': float(r['duration'] or 0.0),
                        'format': str(r['format'] or '')
                    }

            meta_updated = 0
            is_new = not row
            if row:
                audiobook_id = row['id']
                existing_meta = (
                    row['library_id'], row['title'], row['web_id'], row['author'], row['publisher'],
                    row['code'], row['poster'], row['premiered'], float(row['ratings'] or 0.0),
                    row['author_intro'], row['description'], row['folder_name'],
                    float(row['total_duration'] or 0.0), int(row['total_tracks'] or 0), row['file_type']
                )
                incoming_meta = (
                    library_id, meta['title'], meta['web_id'], meta['author'], meta['publisher'],
                    meta['code'], meta['poster'], meta['premiered'], float(meta['ratings'] or 0.0),
                    meta['author_intro'], meta['description'], meta['folder_name'],
                    float(meta['total_duration'] or 0.0), int(meta['total_tracks'] or 0), meta['file_type']
                )
                if existing_meta != incoming_meta:
                    cursor.execute("""
                        UPDATE audiobooks SET
                            library_id = ?,
                            title = ?,
                            web_id = ?,
                            author = ?,
                            publisher = ?,
                            code = ?,
                            poster = ?,
                            premiered = ?,
                            ratings = ?,
                            author_intro = ?,
                            description = ?,
                            folder_name = ?,
                            total_duration = ?,
                            total_tracks = ?,
                            file_type = ?,
                            updated_at = CURRENT_TIMESTAMP
                        WHERE id = ?
                    """, (
                        library_id, meta['title'], meta['web_id'], meta['author'], meta['publisher'],
                        meta['code'], meta['poster'], meta['premiered'], meta['ratings'],
                        meta['author_intro'], meta['description'], meta['folder_name'],
                        meta['total_duration'], meta['total_tracks'], meta['file_type'],
                        audiobook_id
                    ))
                    meta_updated = 1
            else:
                cursor.execute("""
                    INSERT INTO audiobooks (
                        library_id, title, web_id, author, publisher, code, poster,
                        premiered, ratings, author_intro, description,
                        folder_name, folder_path, total_duration, total_tracks, file_type
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, (
                    library_id, meta['title'], meta['web_id'], meta['author'], meta['publisher'],
                    meta['code'], meta['poster'], meta['premiered'], meta['ratings'],
                    meta['author_intro'], meta['description'], meta['folder_name'],
                    meta['folder_path'], meta['total_duration'], meta['total_tracks'],
                    meta['file_type']
                ))
                audiobook_id = cursor.lastrowid
                meta_updated = 1

            track_inserts = 0
            track_updates = 0
            track_deletes = 0
            incoming_paths = set()
            for t in tracks:
                norm_path = os.path.normpath(str(t['file_path']))
                incoming_paths.add(norm_path)
                existing = existing_tracks_full.get(norm_path)
                if not existing:
                    if has_file_mtime_col:
                        cursor.execute("""
                            INSERT INTO audiobook_tracks (
                                audiobook_id, track_number, track_code, filename, file_path, file_mtime, file_size, duration, format
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            audiobook_id, t['track_number'], t['track_code'], t['filename'],
                            norm_path, t['file_mtime'], t['file_size'], t['duration'], t['format']
                        ))
                    else:
                        cursor.execute("""
                            INSERT INTO audiobook_tracks (
                                audiobook_id, track_number, track_code, filename, file_path, file_size, duration, format
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                        """, (
                            audiobook_id, t['track_number'], t['track_code'], t['filename'],
                            norm_path, t['file_size'], t['duration'], t['format']
                        ))
                    track_inserts += 1
                    continue

                changed = (
                    existing['track_number'] != int(t['track_number']) or
                    existing['track_code'] != str(t['track_code'] or '') or
                    existing['filename'] != str(t['filename'] or '') or
                    int(float(existing['file_mtime'] or 0.0)) != int(float(t['file_mtime'] or 0.0)) or
                    existing['file_size'] != int(t['file_size'] or 0) or
                    abs(existing['duration'] - float(t['duration'] or 0.0)) > 0.0001 or
                    existing['format'] != str(t['format'] or '')
                )
                if changed:
                    if has_file_mtime_col:
                        cursor.execute("""
                            UPDATE audiobook_tracks SET
                                track_number = ?,
                                track_code = ?,
                                filename = ?,
                                file_mtime = ?,
                                file_size = ?,
                                duration = ?,
                                format = ?
                            WHERE id = ?
                        """, (
                            t['track_number'], t['track_code'], t['filename'],
                            t['file_mtime'],
                            t['file_size'], t['duration'], t['format'],
                            existing['id']
                        ))
                    else:
                        cursor.execute("""
                            UPDATE audiobook_tracks SET
                                track_number = ?,
                                track_code = ?,
                                filename = ?,
                                file_size = ?,
                                duration = ?,
                                format = ?
                            WHERE id = ?
                        """, (
                            t['track_number'], t['track_code'], t['filename'],
                            t['file_size'], t['duration'], t['format'],
                            existing['id']
                        ))
                    track_updates += 1

            removed_paths = set(existing_tracks_full.keys()) - incoming_paths
            for p in removed_paths:
                cursor.execute("DELETE FROM audiobook_tracks WHERE id = ?", (existing_tracks_full[p]['id'],))
                track_deletes += 1

            conn.commit()
            return {
                'audiobook_id': audiobook_id,
                'is_new': is_new,
                'meta_updated': meta_updated,
                'track_inserts': track_inserts,
                'track_updates': track_updates,
                'track_deletes': track_deletes,
            }
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    # ---- 재생할 때 채우기 (원격 음악: 스캔은 곡 파일을 열지 않는다 - music_enrich_service) ----
    @staticmethod
    def update_track_probe(track_id, duration, title=None, artist=None):
        """곡 길이와 (태그가 있으면) 제목/아티스트를 채운다. 제목/아티스트가 None이면 기존 값을 둔다."""
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "UPDATE audiobook_tracks SET duration = ?, title = COALESCE(?, title), artist = COALESCE(?, artist) "
                    "WHERE id = ?",
                    (float(duration or 0.0), title, artist, int(track_id))
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    @staticmethod
    def refresh_enriched_album(audiobook_id, author=None, poster=None):
        """총 재생시간을 곡 길이 합으로 다시 계산하고, 비어 있을 때만 앨범 아티스트/포스터를 채운다."""
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "UPDATE audiobooks SET total_duration = "
                    "(SELECT COALESCE(SUM(duration), 0) FROM audiobook_tracks WHERE audiobook_id = ?) WHERE id = ?",
                    (int(audiobook_id), int(audiobook_id))
                )
                if author:
                    cursor.execute(
                        "UPDATE audiobooks SET author = ? WHERE id = ? AND COALESCE(author, '') = ''",
                        (author, int(audiobook_id))
                    )
                if poster:
                    cursor.execute(
                        "UPDATE audiobooks SET poster = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ? AND COALESCE(poster, '') = ''",
                        (poster, int(audiobook_id))
                    )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    # ---- 음악 앨범 외부 정보 조회 (lookup_music_album 플러그인 폴백) ----
    _MUSIC_LOOKUP_FIELDS = ('status', 'source', 'artist', 'year', 'genres', 'summary', 'cover_url', 'source_url')

    @staticmethod
    def get_music_lookup(audiobook_id):
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            cursor.execute("SELECT * FROM audiobook_music_lookups WHERE audiobook_id = ?", (int(audiobook_id),))
            row = cursor.fetchone()
        return dict(row) if row else None

    @staticmethod
    def save_music_lookup(audiobook_id, values):
        """조회 결과를 기록한다(같은 앨범이면 덮어쓴다). values: status(필수), source, artist, year, genres, summary, cover_url, source_url"""
        fields = AudiobookRepository._MUSIC_LOOKUP_FIELDS
        params = [int(audiobook_id)] + [values.get(f) for f in fields]
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            try:
                cursor.execute(
                    "INSERT INTO audiobook_music_lookups (audiobook_id, " + ', '.join(fields) + ", looked_up_at) "
                    "VALUES (?, " + ', '.join(['?'] * len(fields)) + ", CURRENT_TIMESTAMP) ON CONFLICT(audiobook_id) DO UPDATE SET status = excluded.status, source = excluded.source, artist = excluded.artist, year = excluded.year, genres = excluded.genres, summary = excluded.summary, cover_url = excluded.cover_url, source_url = excluded.source_url, looked_up_at = excluded.looked_up_at",
                    tuple(params)
                )
                conn.commit()
            except Exception:
                conn.rollback()
                raise

    @staticmethod
    def list_music_lookup_candidates(limit=20):
        """아직 조회하지 않은 음악 카테고리 앨범 중 album.yaml 정보가 없는 것(발매일·소개가 비어 있음)."""
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT a.id, a.library_id, a.title, a.folder_name, a.folder_path, a.author, a.poster
                FROM audiobooks a
                JOIN libraries l ON l.id = a.library_id AND l.content_kind = 'music'
                LEFT JOIN audiobook_music_lookups m ON m.audiobook_id = a.id
                WHERE m.audiobook_id IS NULL
                  AND COALESCE(a.is_deleted, 0) = 0
                  AND COALESCE(a.premiered, '') = ''
                  AND COALESCE(a.description, '') = ''
                ORDER BY a.id ASC
                LIMIT ?
                """,
                (int(limit),)
            )
            rows = cursor.fetchall()
        return [dict(r) for r in rows]

    @staticmethod
    def update_track_tags(audiobook_id, tracks):
        """음악 카테고리 트랙의 표시용 제목/아티스트(title, artist)를 바뀐 것만 갱신한다. 반환: 갱신 행 수."""
        updated = 0
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            try:
                for t in tracks:
                    cursor.execute(
                        "UPDATE audiobook_tracks SET title = ?, artist = ? "
                        "WHERE audiobook_id = ? AND file_path = ? AND (title IS NOT ? OR artist IS NOT ?)",
                        (t.get('title'), t.get('artist'), int(audiobook_id), os.path.normpath(str(t['file_path'])),
                         t.get('title'), t.get('artist'))
                    )
                    updated += cursor.rowcount or 0
                conn.commit()
            except Exception:
                conn.rollback()
                raise
        return updated

    @staticmethod
    def get_folder_rows(library_id):
        """스캐너용: 카테고리의 오디오북 폴더 목록, 삭제(숨김) 여부, 포스터·음악 외부 조회 커버(건너뛴 폴더 표지 채우기)."""
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT a.id, a.folder_path, COALESCE(a.is_deleted, 0) AS is_deleted, a.poster, "
                "COALESCE(a.metadata_locked, 0) AS metadata_locked, "
                "CASE WHEN m.status = 'found' THEN m.cover_url END AS lookup_cover_url "
                "FROM audiobooks a LEFT JOIN audiobook_music_lookups m ON m.audiobook_id = a.id "
                "WHERE a.library_id = ?", (library_id,))
            return [dict(r) for r in cursor.fetchall() if r and r['folder_path']]
        finally:
            conn.close()

    @staticmethod
    def relocate_audiobook(audiobook_id, folder_path, folder_name, track_paths):
        """폴더 이름 변경/이동: 책과 트랙의 경로만 바꿔 id(이어 듣기 기록)를 유지한다. track_paths = [(track_id, new_path)]"""
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            cursor.execute("UPDATE audiobooks SET folder_path = ?, folder_name = ?, is_deleted = 0, deleted_at = NULL, updated_at = CURRENT_TIMESTAMP WHERE id = ?",
                           (folder_path, folder_name, int(audiobook_id)))
            for track_id, new_path in track_paths:
                cursor.execute("UPDATE audiobook_tracks SET file_path = ? WHERE id = ?", (new_path, int(track_id)))
            conn.commit()
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    @staticmethod
    def set_deleted(audiobook_id, deleted):
        """폴더가 사라진 책 숨기기(소프트 삭제) / 다시 나타나면 복원."""
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            if deleted:
                cursor.execute("UPDATE audiobooks SET is_deleted = 1, deleted_at = CURRENT_TIMESTAMP WHERE id = ? AND COALESCE(is_deleted, 0) = 0", (int(audiobook_id),))
            else:
                cursor.execute("UPDATE audiobooks SET is_deleted = 0, deleted_at = NULL WHERE id = ? AND COALESCE(is_deleted, 0) = 1", (int(audiobook_id),))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    @staticmethod
    def get_track_signatures(library_id):
        """스캐너용: 카테고리의 (숨기지 않은) 책마다 트랙 {(책 폴더 기준 상대 경로, 크기)} - 폴더 안 변경 감지에 쓴다."""
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            cursor.execute(
                "SELECT a.folder_path, t.file_path, COALESCE(t.file_size, 0) AS file_size FROM audiobook_tracks t "
                "JOIN audiobooks a ON a.id = t.audiobook_id WHERE a.library_id = ? AND COALESCE(a.is_deleted, 0) = 0",
                (library_id,))
            sigs = {}
            for r in cursor.fetchall():
                folder = os.path.normpath(str(r['folder_path']))
                rel = os.path.relpath(os.path.normpath(str(r['file_path'])), folder)
                sigs.setdefault(folder, set()).add((rel, int(r['file_size'] or 0)))
            return sigs
        finally:
            conn.close()

    @staticmethod
    def update_track_paths(track_paths):
        """파일 이름 변경: 트랙 경로만 바꿔 id(이어 듣기 위치)를 유지한다. track_paths = [(track_id, new_path)]"""
        if not track_paths:
            return 0
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            for track_id, new_path in track_paths:
                cursor.execute("UPDATE audiobook_tracks SET file_path = ? WHERE id = ?", (new_path, int(track_id)))
            conn.commit()
            return len(track_paths)
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    @staticmethod
    def update_poster(row_id, poster):
        """표지 스캔이 표지 소스를 다시 골랐을 때 포스터만 바꾼다(updated_at도 올려 화면 표지 주소 ?t=를 바꾼다)."""
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            cursor.execute("UPDATE audiobooks SET poster = ?, updated_at = CURRENT_TIMESTAMP WHERE id = ?", (poster or '', int(row_id)))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    @staticmethod
    def touch_updated_at(row_id):
        """표지 원본(같은 경로)이 바뀐 것을 스캐너가 알아챘을 때 updated_at만 올려 화면 표지 주소(?t=)를 바꾼다."""
        conn = database.get_connection('audiobook')
        cursor = conn.cursor()
        try:
            cursor.execute("UPDATE audiobooks SET updated_at = CURRENT_TIMESTAMP WHERE id = ?", (int(row_id),))
            conn.commit()
            return cursor.rowcount > 0
        except Exception as e:
            conn.rollback()
            raise e
        finally:
            conn.close()

    @staticmethod
    def get_by_folder_path(folder_path):
        """폴더 경로 기반 오디오북 상세 메타 조회"""
        with database.connection('audiobook') as conn:
            cursor = conn.cursor()
            cursor.execute(
                """
                SELECT id, library_id, title, web_id, author, publisher, code, poster,
                       premiered, ratings, author_intro, description,
                       folder_name, total_duration, total_tracks, file_type,
                       COALESCE(metadata_locked, 0) AS metadata_locked, COALESCE(is_deleted, 0) AS is_deleted
                FROM audiobooks
                WHERE folder_path = ?
                """,
                (folder_path,)
            )
            row = cursor.fetchone()
        return dict(row) if row else None