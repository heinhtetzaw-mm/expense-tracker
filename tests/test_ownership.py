import importlib.util
import os
from pathlib import Path
import sqlite3
import sys
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from flask import template_rendered

ROOT = Path(__file__).resolve().parents[1]


class OwnershipTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Import-time initialization must never touch the real expense database.
        with TemporaryDirectory() as folder:
            real_connect = sqlite3.connect
            with patch.dict(os.environ, {"FLASK_SECRET_KEY": "ownership-test-key"}):
                with patch("sqlite3.connect", side_effect=lambda *a, **k: real_connect(Path(folder) / "import.db")):
                    spec = importlib.util.spec_from_file_location("ownership_test_app", ROOT / "app.py")
                    cls.module = importlib.util.module_from_spec(spec)
                    sys.modules[spec.name] = cls.module
                    spec.loader.exec_module(cls.module)
        cls.module.app.config["TESTING"] = True

    def setUp(self):
        self.temp = TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.module.DATABASE = Path(self.temp.name) / "expenses.db"
        self.module.init_db()
        self.a = self.account("alice")
        self.b = self.account("bob")

    def account(self, username):
        client = self.module.app.test_client()
        password = "test-password-123"
        self.assertEqual(client.post("/register", data=dict(username=username, password=password, confirm_password=password)).status_code, 302)
        self.assertEqual(client.post("/login", data=dict(username=username, password=password)).status_code, 302)
        return client

    def query(self, sql, params=()):
        conn = self.module.get_db_connection()
        try:
            return conn.execute(sql, params).fetchall()
        finally:
            conn.close()

    def add(self, client, amount="850", category="Food", date="2026-12-02", note="Alice lunch", **extra):
        response = client.post("/add", data=dict(amount=amount, category=category, date=date, note=note, **extra))
        self.assertEqual(response.status_code, 302)
        return self.query("SELECT MAX(id) AS id FROM expenses")[0]["id"]

    def context(self, client, url="/"):
        captured = []
        def capture(sender, template, context, **kwargs):
            captured.append(context)
        with template_rendered.connected_to(capture, self.module.app):
            self.assertEqual(client.get(url).status_code, 200)
        return captured[-1]

    def test_lists_totals_and_combined_filters_are_private(self):
        self.add(self.a)
        self.add(self.a, amount="200", category="Transport", date="2026-11-02")
        self.add(self.b, amount="9999", note="Bob only")
        result = self.context(self.a, "/?year=2026&month=12&month_filter=selected&category=Food")
        self.assertEqual([r["note"] for r in result["expenses"]], ["Alice lunch"])
        self.assertEqual(result["total_all"], 1050)
        self.assertEqual(result["total_month"], 850)
        result = self.context(self.b, "/?year=2026&month=12")
        self.assertEqual(result["total_all"], 9999)
        self.assertEqual(len(result["expenses"]), 1)
        for url in ["/", "/?category=Food", "/?year=2026&month=12&month_filter=selected"]:
            self.assertNotIn(b"Bob only", self.a.get(url).data)

    def test_cross_account_view_update_and_delete_are_blocked(self):
        item = self.add(self.a)
        self.assertEqual(self.b.get(f"/edit/{item}").status_code, 404)
        self.assertEqual(self.b.post(f"/edit/{item}", data=dict(amount="1", category="Food", date="2026-12-02", note="Hacked")).status_code, 404)
        self.assertEqual(self.b.post(f"/delete/{item}").status_code, 404)
        row = self.query("SELECT * FROM expenses WHERE id = ?", (item,))[0]
        self.assertEqual(row["amount"], 850)
        self.assertEqual(row["note"], "Alice lunch")

    def test_owner_can_edit_delete_and_cannot_spoof_owner(self):
        bob_id = self.query("SELECT id FROM users WHERE username = 'bob'")[0]["id"]
        item = self.add(self.a, user_id=str(bob_id))
        row = self.query("SELECT user_id FROM expenses WHERE id = ?", (item,))[0]
        self.assertNotEqual(row["user_id"], bob_id)
        self.assertEqual(self.a.get(f"/edit/{item}").status_code, 200)
        self.assertEqual(self.a.post(f"/edit/{item}", data=dict(amount="900", category="Shopping", date="2026-12-03", note="Updated", user_id=bob_id)).status_code, 302)
        self.assertEqual(self.query("SELECT amount FROM expenses WHERE id = ?", (item,))[0]["amount"], 900)
        self.assertEqual(self.a.post(f"/delete/{item}").status_code, 302)
        self.assertEqual(self.query("SELECT * FROM expenses WHERE id = ?", (item,)), [])

    def test_anonymous_and_stale_sessions_cannot_use_expense_routes(self):
        item = self.add(self.a)
        client = self.module.app.test_client()
        for stale in [False, True]:
            if stale:
                with client.session_transaction() as session:
                    session["user_id"] = 999999
            for method, url in [("get", "/"), ("get", f"/edit/{item}"), ("post", "/add"), ("post", f"/edit/{item}"), ("post", f"/delete/{item}")]:
                response = getattr(client, method)(url)
                self.assertEqual(response.status_code, 302)
                self.assertEqual(response.location, "/login")
        self.assertEqual(len(self.query("SELECT * FROM expenses")), 1)

    def test_legacy_migration_preserves_unassigned_records_and_is_repeatable(self):
        conn = self.module.get_db_connection()
        conn.execute("DROP TABLE expenses")
        conn.execute("CREATE TABLE expenses (id INTEGER PRIMARY KEY, amount REAL NOT NULL, category TEXT NOT NULL, date TEXT NOT NULL, note TEXT)")
        conn.execute("INSERT INTO expenses VALUES (42, 12345, 'Food', '2026-12-02', 'Legacy record')")
        conn.commit()
        conn.close()
        self.module.init_db()
        self.module.init_db()
        row = self.query("SELECT * FROM expenses WHERE id = 42")[0]
        self.assertEqual(row["note"], "Legacy record")
        self.assertIsNone(row["user_id"])
        for client in [self.a, self.b]:
            result = self.context(client, "/?year=2026&month=12")
            self.assertEqual(result["total_all"], 0)
            self.assertEqual(result["expenses"], [])
            self.assertEqual(client.get('/edit/42').status_code, 404)
            self.assertEqual(client.post('/delete/42').status_code, 404)

    def test_foreign_keys_and_logout(self):
        conn = self.module.get_db_connection()
        try:
            with self.assertRaises(sqlite3.IntegrityError):
                conn.execute("INSERT INTO expenses (amount, category, date, user_id) VALUES (1, 'Food', '2026-12-02', 999999)")
        finally:
            conn.close()
        self.assertEqual(self.a.post('/logout').status_code, 302)
        self.assertEqual(self.a.get('/').location, '/login')


if __name__ == "__main__":
    unittest.main()
