import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from travel_diary import runtime
from travel_diary.storage import Database


class CloudStorageTests(unittest.TestCase):
    day = "2026-05-16"

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        settings = patch.multiple(
            runtime, CONFIG_PATH=self.root / "config.json", LEGACY_CONFIG_PATH=self.root / "legacy.json",
        )
        settings.start()
        self.addCleanup(settings.stop)
        self.db = Database(self.root / "local.db")
        self.addCleanup(self.db.close)
        self.db.save_daily_goal(self.day, "Local diary")

    def _snapshot(self, key: str) -> Path:
        path = self.root / "snapshot.db"
        with closing(Database(self.root / "other.db")) as other:
            other.save_daily_goal(self.day, "Cloud diary")
            other.backup_to(path, key)
        return path

    def test_wrong_sync_key_keeps_local_connection_and_allows_retry(self):
        snapshot = self._snapshot("snapshot-key")
        original_cloud = snapshot.read_bytes()
        connection = self.db.conn

        with self.assertRaisesRegex(RuntimeError, "同步密钥"):
            self.db.restore_from(snapshot, "wrong-key")

        self.assertIs(self.db.conn, connection)
        self.assertEqual(self.db.get_daily_goal(self.day), "Local diary")
        self.assertTrue(self.db.save_daily_goal(self.day, "Still writable"))
        self.db.restore_from(snapshot, "snapshot-key")

        self.assertIs(self.db.conn, connection)
        self.assertEqual(self.db.get_daily_goal(self.day), "Cloud diary")
        self.assertTrue(self.db.save_daily_goal(self.day, "Saved after restore"))
        with closing(Database(self.db.db_path)) as reopened:
            self.assertEqual(reopened.get_daily_goal(self.day), "Saved after restore")
        self.assertEqual(snapshot.read_bytes(), original_cloud)

    def test_legacy_plaintext_snapshot_migrates_before_restore(self):
        snapshot = self.root / "legacy.db"
        with closing(sqlite3.connect(snapshot)) as connection:
            connection.executescript(
                """
                CREATE TABLE tasks (id INTEGER PRIMARY KEY, title TEXT, sort_order INTEGER, is_active INTEGER);
                INSERT INTO tasks VALUES (1, 'Legacy task', 1, 1);
                CREATE TABLE diary_entries (
                    id INTEGER PRIMARY KEY, entry_date TEXT, task_id INTEGER, content TEXT,
                    updated_at TEXT, UNIQUE(entry_date, task_id)
                );
                INSERT INTO diary_entries VALUES (1, '2026-05-16', 1, 'Legacy entry', '12:00');
                """
            )

        self.db.restore_from(snapshot)

        self.assertEqual(self.db.get_entry_parts(self.day, 1), ("Legacy entry", ""))
        with self.db.db_path.open("rb") as file:
            self.assertNotEqual(file.read(16), b"SQLite format 3\x00")

    def test_missing_or_unrelated_snapshot_cannot_replace_diary(self):
        missing = self.root / "missing.db"
        with self.assertRaises(FileNotFoundError):
            self.db.restore_from(missing)
        self.assertFalse(missing.exists())

        unrelated = self.root / "unrelated.db"
        with closing(sqlite3.connect(unrelated)) as connection:
            connection.execute("CREATE TABLE another_app (name TEXT)")
        with self.assertRaisesRegex(RuntimeError, "缺少日记表"):
            self.db.restore_from(unrelated)
        self.assertEqual(self.db.get_daily_goal(self.day), "Local diary")

    def test_schema_error_on_staged_copy_keeps_local_diary(self):
        snapshot = self._snapshot("snapshot-key")
        with closing(self.db._open_db_connection(snapshot, "snapshot-key")) as connection:
            connection.execute("DROP TABLE settings")
            connection.execute("CREATE TABLE settings (unrelated_column TEXT)")
            connection.commit()
        with self.assertRaisesRegex(Exception, "key"):
            self.db.restore_from(snapshot, "snapshot-key")
        self.assertEqual(self.db.get_daily_goal(self.day), "Local diary")
        self.assertTrue(self.db.save_daily_goal(self.day, "Still writable"))

    def test_failed_publish_preserves_previous_snapshot(self):
        target = self._snapshot("snapshot-key")
        original = target.read_bytes()
        with patch.object(Path, "replace", side_effect=PermissionError("test destination is busy")):
            with self.assertRaises(PermissionError):
                self.db.backup_to(target, "snapshot-key")
        self.assertEqual(target.read_bytes(), original)
        self.assertFalse(list(self.root.glob("*.tmp")))
