import datetime
import hashlib
import os
import secrets
import shutil
import sqlite3
import tempfile
import uuid
from contextlib import closing
from pathlib import Path
from typing import Optional

from . import crypto as attachment_crypto
from .runtime import CONFIG_PATH, get_attachments_dir, get_local_setting, set_local_setting

try:
    from pysqlcipher3 import dbapi2 as sqlcipher_dbapi
except Exception:
    try:
        from sqlcipher3 import dbapi2 as sqlcipher_dbapi
    except Exception:
        sqlcipher_dbapi = None

try:
    from werkzeug.security import check_password_hash, generate_password_hash
except Exception:
    check_password_hash = None
    generate_password_hash = None


class Database:
    def __init__(self, db_path: Path):
        self.db_path = db_path
        if sqlcipher_dbapi is None:
            raise RuntimeError("缺少 SQLCipher Python 驱动（pysqlcipher3 或 sqlcipher3）。")
        self._db_encryption_key = (get_local_setting("db_encryption_key") or "").strip()
        # Attachment encryption passphrase. Defaults to DB key so single-machine
        # behavior is unchanged; MainWindow overrides this with the effective
        # cloud snapshot key (= user-supplied sync key, falling back to DB key)
        # so cross-device sync works when both devices share the sync key.
        self._ensure_encrypted_database()
        self._attachment_passphrase = self._db_encryption_key
        self.conn = self._open_connection()
        try:
            self._last_commit_mtime: float = db_path.stat().st_mtime
        except OSError:
            self._last_commit_mtime = 0.0
        self._create_tables(self.conn)
        self._record_db_mtime()
        self._migrate_password_to_local()

    def set_attachment_passphrase(self, passphrase: str) -> None:
        self._attachment_passphrase = (passphrase or "").strip()

    def get_attachment_passphrase(self) -> str:
        return self._attachment_passphrase

    def _open_connection(self) -> sqlite3.Connection:
        conn = self._open_db_connection(self.db_path, self._db_encryption_key)
        if self._db_encryption_key and sqlcipher_dbapi is not None:
            conn.row_factory = sqlcipher_dbapi.Row
        else:
            conn.row_factory = sqlite3.Row
        return conn

    @staticmethod
    def _escape_sql_literal(value: str) -> str:
        return value.replace("'", "''")

    @classmethod
    def encryption_supported(cls) -> bool:
        return sqlcipher_dbapi is not None

    def encryption_enabled(self) -> bool:
        return bool(self._db_encryption_key)

    def get_encryption_key(self) -> str:
        return self._db_encryption_key

    def _open_db_connection(self, db_path: Path, key: str = "", *, read_only: bool = False):
        driver = sqlcipher_dbapi if key else sqlite3
        if read_only:
            conn = driver.connect(f"{db_path.resolve().as_uri()}?mode=ro", uri=True)
        else:
            conn = driver.connect(str(db_path))
        try:
            if key:
                cursor = conn.cursor()
                cursor.execute(f"PRAGMA key = '{self._escape_sql_literal(key)}'")
                cursor.close()
            if key or read_only:
                conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
        except Exception:
            conn.close()
            raise
        return conn

    def _open_plain_connection(self):
        return sqlite3.connect(str(self.db_path))

    def _open_cipher_connection(self, db_path: Path, key: str):
        return self._open_db_connection(db_path, key)

    @staticmethod
    def _is_backup_target_type_mismatch(exc: Exception) -> bool:
        message = str(exc)
        return "backup() argument 'target' must be" in message and "Connection" in message

    def _copy_connection_data(self, source_conn, target_conn) -> None:
        try:
            source_conn.backup(target_conn)
            return
        except Exception as exc:
            if not self._is_backup_target_type_mismatch(exc):
                raise

        # Fallback for mixed sqlite3/sqlcipher3 DB-API connection classes.
        dump_script = "\n".join(source_conn.iterdump())
        target_conn.executescript(dump_script)

    def _migrate_plaintext_db_by_backup(self, new_key: str) -> None:
        temp_path = self.db_path.with_suffix(self.db_path.suffix + ".enc_tmp")
        temp_path.unlink(missing_ok=True)
        plain_conn = self._open_plain_connection()
        try:
            # Ensure source is a readable plaintext sqlite file.
            plain_conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
            cipher_conn = self._open_cipher_connection(temp_path, new_key)
            try:
                self._copy_connection_data(plain_conn, cipher_conn)
                cipher_conn.commit()
            finally:
                cipher_conn.close()
        finally:
            plain_conn.close()
        temp_path.replace(self.db_path)

    def _migrate_plaintext_db_by_dump(self, new_key: str) -> None:
        temp_path = self.db_path.with_suffix(self.db_path.suffix + ".enc_tmp")
        temp_path.unlink(missing_ok=True)
        plain_conn = self._open_plain_connection()
        try:
            plain_conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
            dump_script = "\n".join(plain_conn.iterdump())
        finally:
            plain_conn.close()

        cipher_conn = self._open_cipher_connection(temp_path, new_key)
        try:
            cipher_conn.executescript(dump_script)
            cipher_conn.commit()
        finally:
            cipher_conn.close()
        temp_path.replace(self.db_path)

    def _ensure_encrypted_database(self) -> None:
        key = self._db_encryption_key
        has_data = self.db_path.exists() and self.db_path.stat().st_size > 0
        if has_data and key:
            try:
                self._open_cipher_connection(self.db_path, key).close()
                return
            except sqlcipher_dbapi.DatabaseError:
                pass

        if has_data:
            plain_uri = f"{self.db_path.resolve().as_uri()}?mode=ro"
            try:
                with closing(sqlite3.connect(plain_uri, uri=True)) as plain_conn:
                    plain_conn.execute("SELECT count(*) FROM sqlite_master").fetchone()
            except sqlite3.DatabaseError as exc:
                if getattr(exc, "sqlite_errorname", "") == "SQLITE_NOTADB" or str(exc) == "file is not a database":
                    key_status = "当前密钥无法打开数据库" if key else "本机未找到数据库加密密钥"
                    raise RuntimeError(
                        f"{key_status}。文件 {self.db_path} 可能已加密或已损坏。\n"
                        f"如有原来的配置，请恢复到 {CONFIG_PATH}。"
                    ) from exc
                raise RuntimeError(f"读取旧数据库 {self.db_path} 失败。\n{exc}") from exc

        if not key:
            key = secrets.token_hex(32)
            # Save the key before replacing any existing plaintext database.
            set_local_setting("db_encryption_key", key)

        if has_data:
            try:
                self._migrate_plaintext_db_by_backup(key)
            except Exception:
                try:
                    self._migrate_plaintext_db_by_dump(key)
                except Exception as fallback_exc:
                    raise RuntimeError(
                        f"旧数据库自动迁移到加密格式失败。\n{self.db_path}\n{fallback_exc}"
                    ) from fallback_exc
        self._db_encryption_key = key

    def reconnect(self) -> None:
        new_conn = self._open_connection()
        old_conn = self.conn
        try:
            self._create_tables(new_conn)
        except Exception:
            new_conn.close()
            raise
        self.conn = new_conn
        try:
            old_conn.close()
        except Exception:
            pass
        self._record_db_mtime()

    def close(self) -> None:
        try:
            self.conn.close()
        except Exception:
            pass

    def _commit(self) -> None:
        self.conn.commit()
        self._record_db_mtime()

    def _record_db_mtime(self) -> None:
        try:
            self._last_commit_mtime = self.db_path.stat().st_mtime
        except OSError:
            pass

    def _create_tables(self, conn):
        cur = conn.cursor()
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS tasks (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS diary_entries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entry_date TEXT NOT NULL,
                task_id INTEGER NOT NULL,
                content TEXT NOT NULL DEFAULT '',
                progress_content TEXT NOT NULL DEFAULT '',
                notes_content TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                UNIQUE(entry_date, task_id),
                FOREIGN KEY(task_id) REFERENCES tasks(id)
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS diary_attachments (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                entry_date TEXT NOT NULL,
                task_id INTEGER NOT NULL,
                section TEXT NOT NULL,
                display_name TEXT NOT NULL,
                file_path TEXT NOT NULL,
                added_at TEXT NOT NULL,
                encrypted INTEGER NOT NULL DEFAULT 0,
                FOREIGN KEY(task_id) REFERENCES tasks(id)
            )
            """
        )
        try:
            cur.execute("ALTER TABLE diary_attachments ADD COLUMN encrypted INTEGER NOT NULL DEFAULT 0")
        except Exception:
            pass
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS countdowns (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                target_date TEXT NOT NULL,
                sort_order INTEGER NOT NULL DEFAULT 0
            )
            """
        )
        cur.execute(
            """
            CREATE TABLE IF NOT EXISTS daily_goals (
                entry_date TEXT PRIMARY KEY,
                goal TEXT NOT NULL DEFAULT ''
            )
            """
        )
        self._ensure_diary_entries_columns(conn)

        conn.execute("INSERT OR IGNORE INTO settings (key, value) VALUES ('current_date', ?)", (self.today_str(),))

        task_count = conn.execute("SELECT COUNT(*) FROM tasks").fetchone()[0]
        if task_count == 0:
            default_tasks = [
                "今日主要目标",
                "重要任务 1",
                "重要任务 2",
                "今日收获",
                "复盘与备注",
            ]
            for i, title in enumerate(default_tasks, start=1):
                conn.execute(
                    "INSERT INTO tasks (title, sort_order, is_active) VALUES (?, ?, 1)",
                    (title, i),
                )
        conn.commit()

    @staticmethod
    def _ensure_diary_entries_columns(conn):
        columns = {
            row[1]
            for row in conn.execute("PRAGMA table_info(diary_entries)").fetchall()
        }
        if "progress_content" not in columns:
            conn.execute("ALTER TABLE diary_entries ADD COLUMN progress_content TEXT NOT NULL DEFAULT ''")
        if "notes_content" not in columns:
            conn.execute("ALTER TABLE diary_entries ADD COLUMN notes_content TEXT NOT NULL DEFAULT ''")

        # Backfill old single-field content into progress_content when split fields are empty.
        conn.execute(
            """
            UPDATE diary_entries
            SET progress_content = content
            WHERE COALESCE(progress_content, '') = ''
              AND COALESCE(notes_content, '') = ''
              AND COALESCE(content, '') <> ''
            """
        )

    @staticmethod
    def today_str() -> str:
        now = datetime.datetime.now()
        # 凌晨四点前仍算前一天
        if now.hour < 4:
            return (now.date() - datetime.timedelta(days=1)).isoformat()
        return now.date().isoformat()

    @staticmethod
    def now_str() -> str:
        return datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")

    def get_setting(self, key: str):
        row = self.conn.execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None

    def set_setting(self, key: str, value: str):
        self.conn.execute(
            """
            INSERT INTO settings (key, value) VALUES (?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """,
            (key, value),
        )
        self._commit()

    def _migrate_password_to_local(self) -> None:
        if get_local_setting("password_hash") is None:
            db_hash = self.get_setting("password_hash")
            if db_hash is not None:
                set_local_setting("password_hash", db_hash)
                self.conn.execute("DELETE FROM settings WHERE key = 'password_hash'")
                self._commit()

    def has_password(self) -> bool:
        return get_local_setting("password_hash") is not None

    @staticmethod
    def _is_legacy_sha256_hash(value: str) -> bool:
        if len(value) != 64:
            return False
        return all(ch in "0123456789abcdef" for ch in value.lower())

    def set_password(self, password: str):
        if generate_password_hash is not None:
            hashed = generate_password_hash(password)
        else:
            # Fallback to legacy hashing when Werkzeug is unavailable.
            hashed = hashlib.sha256(password.encode("utf-8")).hexdigest()
        set_local_setting("password_hash", hashed)

    def verify_password(self, password: str) -> bool:
        saved = get_local_setting("password_hash")
        if not saved:
            return False
        # Preferred: Werkzeug hash schemes (scrypt / pbkdf2).
        if not self._is_legacy_sha256_hash(saved):
            if check_password_hash is None:
                return False
            return bool(check_password_hash(saved, password))
        # Legacy compatibility: one-shot SHA256. Auto-upgrade after successful login.
        digest = hashlib.sha256(password.encode("utf-8")).hexdigest()
        ok = saved == digest
        if ok and generate_password_hash is not None:
            set_local_setting("password_hash", generate_password_hash(password))
        return ok

    def backup_to(self, target_path: Path, snapshot_key: Optional[str] = None) -> None:
        target = Path(target_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target_key = (snapshot_key if snapshot_key is not None else self._db_encryption_key).strip()
        temp_target = target.with_name(f".{target.name}.{uuid.uuid4().hex}.tmp")
        try:
            with closing(self._open_db_connection(temp_target, target_key)) as dst:
                self._copy_connection_data(self.conn, dst)
                dst.commit()
            temp_target.replace(target)
        finally:
            temp_target.unlink(missing_ok=True)

    def _open_snapshot(self, path: Path, snapshot_key: Optional[str]):
        preferred_key = (snapshot_key or "").strip()
        source_keys = dict.fromkeys(key for key in (preferred_key, self._db_encryption_key) if key)
        source_keys[""] = None

        last_exc: Optional[Exception] = None
        for key in source_keys:
            try:
                return self._open_db_connection(path, key, read_only=True)
            except (sqlite3.Error, sqlcipher_dbapi.Error) as exc:
                last_exc = exc
        raise RuntimeError("无法打开云存档。请检查同步密钥或存档文件。") from last_exc

    def restore_from(self, snapshot_path: Path, snapshot_key: Optional[str] = None) -> None:
        path = Path(snapshot_path)
        if not path.is_file():
            raise FileNotFoundError(f"未找到云存档文件 {path}")

        with tempfile.TemporaryDirectory(prefix="td_restore_", dir=self.db_path.parent, ignore_cleanup_errors=True) as folder:
            prepared_path = Path(folder) / self.db_path.name
            with closing(self._open_snapshot(path, snapshot_key)) as source:
                tables = {row[0] for row in source.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
                if not {"tasks", "diary_entries"}.issubset(tables):
                    raise RuntimeError("云存档缺少日记表。")
                with closing(self._open_db_connection(prepared_path, self._db_encryption_key)) as prepared:
                    self._copy_connection_data(source, prepared)
                    self._create_tables(prepared)
                    if prepared.execute("PRAGMA quick_check").fetchone()[0] != "ok":
                        raise RuntimeError("云存档完整性检查失败。")
                    # SQLite commits the backup to the live connection only after all pages are copied.
                    prepared.backup(self.conn)
        self._record_db_mtime()

    def ensure_day_rollover(self):
        stored_date = self.get_setting("current_date")
        today = self.today_str()
        if stored_date != today:
            self.set_setting("current_date", today)

    def get_current_date(self) -> str:
        self.ensure_day_rollover()
        return self.get_setting("current_date") or self.today_str()

    def get_tasks(self):
        return self.conn.execute(
            """
            SELECT id, title, sort_order
            FROM tasks
            WHERE is_active = 1
            ORDER BY sort_order, id
            """
        ).fetchall()

    def add_task(self, title: str):
        title = title.strip()
        if not title:
            return
        max_order_row = self.conn.execute("SELECT COALESCE(MAX(sort_order), 0) AS m FROM tasks").fetchone()
        next_order = int(max_order_row["m"]) + 1
        self.conn.execute(
            "INSERT INTO tasks (title, sort_order, is_active) VALUES (?, ?, 1)",
            (title, next_order),
        )
        self._commit()

    def rename_task(self, task_id: int, new_title: str):
        new_title = new_title.strip()
        if not new_title:
            return
        self.conn.execute("UPDATE tasks SET title = ? WHERE id = ?", (new_title, task_id))
        self._commit()

    def delete_task(self, task_id: int) -> list:
        """Soft-delete a task: remove its attachments + entries on/after today,
        unlink the on-disk attachment files, and mark the task inactive.
        Returns the list of stored relative paths that were removed so the
        caller can mirror the deletions to a cloud directory."""
        cutoff_date = self.today_str()
        attachment_rows = self.conn.execute(
            """
            SELECT file_path
            FROM diary_attachments
            WHERE task_id = ? AND entry_date >= ?
            """,
            (task_id, cutoff_date),
        ).fetchall()
        removed_rels = [row["file_path"] for row in attachment_rows if row["file_path"]]

        self.conn.execute(
            "DELETE FROM diary_attachments WHERE task_id = ? AND entry_date >= ?",
            (task_id, cutoff_date),
        )
        self.conn.execute(
            "DELETE FROM diary_entries WHERE task_id = ? AND entry_date >= ?",
            (task_id, cutoff_date),
        )
        self.conn.execute("UPDATE tasks SET is_active = 0 WHERE id = ?", (task_id,))
        self._commit()

        for rel in removed_rels:
            try:
                file_path = self._resolve_attachment_path(rel)
                if file_path.exists():
                    file_path.unlink()
            except Exception:
                pass

        return removed_rels

    def move_task(self, task_id: int, direction: int):
        tasks = list(self.get_tasks())
        idx = next((i for i, row in enumerate(tasks) if row["id"] == task_id), None)
        if idx is None:
            return
        new_idx = idx + direction
        if new_idx < 0 or new_idx >= len(tasks):
            return
        tasks[idx], tasks[new_idx] = tasks[new_idx], tasks[idx]
        for order, row in enumerate(tasks, start=1):
            self.conn.execute(
                "UPDATE tasks SET sort_order = ? WHERE id = ?",
                (order, row["id"]),
            )
        self._commit()

    def get_entry_parts(self, entry_date: str, task_id: int) -> tuple[str, str]:
        row = self.conn.execute(
            """
            SELECT content, progress_content, notes_content
            FROM diary_entries
            WHERE entry_date = ? AND task_id = ?
            """,
            (entry_date, task_id),
        ).fetchone()
        if not row:
            return "", ""

        progress = row["progress_content"] or ""
        notes = row["notes_content"] or ""
        if not progress and not notes and row["content"]:
            progress = row["content"]
        return progress, notes

    def _merge_legacy_content(self, progress_content: str, notes_content: str) -> str:
        progress_content = progress_content.strip()
        notes_content = notes_content.strip()
        if progress_content and notes_content:
            return f"[进展]\n{progress_content}\n\n[思考/备注]\n{notes_content}"
        if progress_content:
            return progress_content
        if notes_content:
            return notes_content
        return ""

    def save_entry_parts(self, entry_date: str, task_id: int, progress_content: str, notes_content: str) -> bool:
        legacy_content = self._merge_legacy_content(progress_content, notes_content)
        existing = self.conn.execute(
            """
            SELECT content, progress_content, notes_content
            FROM diary_entries
            WHERE entry_date = ? AND task_id = ?
            """,
            (entry_date, task_id),
        ).fetchone()

        if existing:
            old_content = existing["content"] or ""
            old_progress = existing["progress_content"] or ""
            old_notes = existing["notes_content"] or ""
            if (
                old_content == legacy_content
                and old_progress == progress_content
                and old_notes == notes_content
            ):
                return False
            self.conn.execute(
                """
                UPDATE diary_entries
                SET content = ?, progress_content = ?, notes_content = ?, updated_at = ?
                WHERE entry_date = ? AND task_id = ?
                """,
                (legacy_content, progress_content, notes_content, self.now_str(), entry_date, task_id),
            )
            self._commit()
            return True

        if not progress_content and not notes_content:
            return False

        self.conn.execute(
            """
            INSERT INTO diary_entries (entry_date, task_id, content, progress_content, notes_content, updated_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (entry_date, task_id, legacy_content, progress_content, notes_content, self.now_str()),
        )
        self._commit()
        return True

    @staticmethod
    def attachments_encryption_enabled() -> bool:
        return True

    def add_attachment(self, entry_date: str, task_id: int, section: str, source_path: str):
        source = Path(source_path)
        if not source.exists() or not source.is_file():
            return False

        attachments_dir = get_attachments_dir()
        attachments_dir.mkdir(parents=True, exist_ok=True)
        target_dir = attachments_dir / entry_date / str(task_id) / section
        target_dir.mkdir(parents=True, exist_ok=True)

        ext = source.suffix.lower()
        unique_name = f"{datetime.datetime.now().strftime('%H%M%S')}_{uuid.uuid4().hex[:8]}{ext}"
        target_path = target_dir / unique_name

        encrypt_enabled = self.attachments_encryption_enabled() and bool(self._attachment_passphrase)
        if encrypt_enabled:
            target_path = target_path.with_name(target_path.name + ".enc")
            attachment_crypto.encrypt_file(source, target_path, self._attachment_passphrase)
            encrypted_flag = 1
        else:
            shutil.copy2(source, target_path)
            encrypted_flag = 0

        existing_entry = self.conn.execute(
            """
            SELECT 1
            FROM diary_entries
            WHERE entry_date = ? AND task_id = ?
            LIMIT 1
            """,
            (entry_date, task_id),
        ).fetchone()
        if not existing_entry:
            self.conn.execute(
                """
                INSERT INTO diary_entries (entry_date, task_id, content, progress_content, notes_content, updated_at)
                VALUES (?, ?, '', '', '', ?)
                """,
                (entry_date, task_id, self.now_str()),
            )

        stored_path = target_path.relative_to(attachments_dir).as_posix()
        self.conn.execute(
            """
            INSERT INTO diary_attachments (entry_date, task_id, section, display_name, file_path, added_at, encrypted)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (entry_date, task_id, section, source.name, stored_path, self.now_str(), encrypted_flag),
        )
        self._commit()
        return True

    @staticmethod
    def _resolve_attachment_path(stored_value: str) -> Path:
        p = Path(stored_value.replace("\\", "/"))
        if p.is_absolute():
            return p
        return get_attachments_dir() / p

    def get_attachments(self, entry_date: str, task_id: int, section: str):
        rows = self.conn.execute(
            """
            SELECT id, display_name, file_path, added_at
            FROM diary_attachments
            WHERE entry_date = ? AND task_id = ? AND section = ?
            ORDER BY id
            """,
            (entry_date, task_id, section),
        ).fetchall()
        return [
            {
                "id": row["id"],
                "display_name": row["display_name"],
                "file_path": str(self._resolve_attachment_path(row["file_path"])),
                "added_at": row["added_at"],
            }
            for row in rows
        ]

    def delete_attachment(self, attachment_id: int) -> Optional[str]:
        """Delete an attachment row + its on-disk file. Returns the stored
        relative path (POSIX, e.g. '2026-05-19/3/progress/xxx.png.enc') so the
        caller can mirror the deletion to a cloud directory. Returns None if
        the attachment_id was unknown."""
        row = self.conn.execute(
            "SELECT file_path FROM diary_attachments WHERE id = ?",
            (attachment_id,),
        ).fetchone()
        if not row:
            return None

        stored_rel = row["file_path"]
        file_path = self._resolve_attachment_path(stored_rel)
        self.conn.execute("DELETE FROM diary_attachments WHERE id = ?", (attachment_id,))
        self._commit()

        try:
            if file_path.exists():
                file_path.unlink()
        except Exception:
            pass
        return stored_rel

    def get_distinct_attachment_paths(self) -> list:
        rows = self.conn.execute(
            "SELECT DISTINCT file_path FROM diary_attachments"
        ).fetchall()
        return [row["file_path"] for row in rows]

    def get_countdowns(self):
        return self.conn.execute(
            "SELECT id, name, target_date FROM countdowns ORDER BY sort_order, id"
        ).fetchall()

    def add_countdown(self, name: str, target_date: str):
        max_order = self.conn.execute(
            "SELECT COALESCE(MAX(sort_order), 0) FROM countdowns"
        ).fetchone()[0]
        self.conn.execute(
            "INSERT INTO countdowns (name, target_date, sort_order) VALUES (?, ?, ?)",
            (name, target_date, int(max_order) + 1),
        )
        self._commit()

    def update_countdown(self, countdown_id: int, name: str, target_date: str):
        self.conn.execute(
            "UPDATE countdowns SET name = ?, target_date = ? WHERE id = ?",
            (name, target_date, countdown_id),
        )
        self._commit()

    def delete_countdown(self, countdown_id: int):
        self.conn.execute("DELETE FROM countdowns WHERE id = ?", (countdown_id,))
        self._commit()

    def get_daily_goal(self, entry_date: str) -> str:
        row = self.conn.execute(
            "SELECT goal FROM daily_goals WHERE entry_date = ?",
            (entry_date,),
        ).fetchone()
        return row["goal"] if row else ""

    def save_daily_goal(self, entry_date: str, goal: str) -> bool:
        existing = self.conn.execute(
            "SELECT goal FROM daily_goals WHERE entry_date = ?",
            (entry_date,),
        ).fetchone()
        if existing and existing["goal"] == goal:
            return False
        self.conn.execute(
            """
            INSERT INTO daily_goals (entry_date, goal) VALUES (?, ?)
            ON CONFLICT(entry_date) DO UPDATE SET goal = excluded.goal
            """,
            (entry_date, goal),
        )
        self._commit()
        return True

    def get_all_dates(self):
        rows = self.conn.execute(
            """
            SELECT DISTINCT entry_date
            FROM diary_entries
            ORDER BY entry_date DESC
            """
        ).fetchall()
        return [row["entry_date"] for row in rows]

    def get_entries_for_date(self, entry_date: str):
        return self.conn.execute(
            """
            SELECT t.id AS task_id, t.title, d.content, d.progress_content, d.notes_content
            FROM diary_entries d
            JOIN tasks t ON t.id = d.task_id
            WHERE d.entry_date = ?
            ORDER BY t.sort_order, t.id
            """,
            (entry_date,),
        ).fetchall()
