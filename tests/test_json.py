import os
import tempfile
import unittest
from pathlib import Path

from budgetbuddy.db import create_new_db, dump_app_data
from budgetbuddy.errors import ValidationError
from budgetbuddy.importdata import validated_dump
from budgetbuddy.model import Store


class JsonImportTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.environ["XDG_DATA_HOME"] = str(Path(self.tmp.name) / "data")
        os.environ["XDG_CONFIG_HOME"] = str(Path(self.tmp.name) / "config")
        os.environ["XDG_STATE_HOME"] = str(Path(self.tmp.name) / "state")
        self.conn = create_new_db()

    def tearDown(self):
        self.conn.close()

    def test_valid_export_loads(self):
        data = dump_app_data(self.conn)
        out = validated_dump(data)
        self.assertEqual(len(out["entity_types"]), 7)

    def test_duplicate_type_name_refused(self):
        data = dump_app_data(self.conn)
        data["entity_types"].append(
            {"id": 99, "name": "checking account", "kind": "checking", "frequency": None}
        )
        with self.assertRaises(ValidationError):
            validated_dump(data)
