import os
import sys
import tempfile
import unittest
from pathlib import Path

from budgetbuddy import SCHEMA_VERSION
from budgetbuddy.db import (
    SCHEMA_SQL,
    create_new_db,
    dump_app_data,
    export_json,
    parse_export,
    quick_check,
    rotate_backups,
    schema_version,
)
from budgetbuddy.paths import backup_path, db_path


class DbTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["XDG_DATA_HOME"] = str(Path(self.tmp.name) / "data")
        os.environ["XDG_CONFIG_HOME"] = str(Path(self.tmp.name) / "config")
        os.environ["XDG_STATE_HOME"] = str(Path(self.tmp.name) / "state")

    def test_create_schema_and_defaults(self):
        conn = create_new_db()
        self.assertTrue(quick_check(conn))
        self.assertEqual(schema_version(conn), SCHEMA_VERSION)
        n = conn.execute("SELECT COUNT(*) FROM entity_types").fetchone()[0]
        self.assertEqual(n, 7)
        kinds = {
            r[0]
            for r in conn.execute("SELECT DISTINCT kind FROM entity_types")
        }
        self.assertEqual(kinds, {"checking", "loan", "card", "expense", "income"})
        conn.close()
        if sys.platform != "win32":  # Windows has no owner-only mode bits (the user folder is private)
            mode = db_path().stat().st_mode & 0o777
            self.assertEqual(mode, 0o600)

    @unittest.skipIf(sys.platform == "win32", "Windows has no owner-only mode bits")
    def test_data_dir_is_private(self):
        create_new_db().close()
        mode = db_path().parent.stat().st_mode & 0o777
        self.assertEqual(mode, 0o700)

    def test_backup_rotation(self):
        conn = create_new_db()
        rotate_backups(conn)
        self.assertTrue(backup_path(1).exists())
        conn.execute(
            "UPDATE settings SET match_window_days = 7 WHERE id = 1"
        )
        conn.commit()
        rotate_backups(conn)
        self.assertTrue(backup_path(1).exists())
        self.assertTrue(backup_path(2).exists())
        conn.close()

    def test_json_round_trip(self):
        conn = create_new_db()
        path = Path(self.tmp.name) / "out.json"
        export_json(conn, path)
        data = parse_export(path.read_text(encoding="utf-8"))
        self.assertEqual(data["schema_version"], SCHEMA_VERSION)
        self.assertEqual(len(data["entity_types"]), 7)
        again = dump_app_data(conn)
        self.assertEqual(data["entity_types"], again["entity_types"])
        conn.close()

    def test_schema_sql_covers_all_tables(self):
        for name in (
            "entity_types",
            "entities",
            "amount_history",
            "rules",
            "month_entries",
            "ignored",
            "settings",
        ):
            self.assertIn(f"CREATE TABLE {name}", SCHEMA_SQL)
