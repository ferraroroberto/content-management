r"""Table and column names reach Postgres as quoted identifiers.

They come from Notion property names, so the statements are composed with
``psycopg2.sql`` rather than spliced into the text. No database: the cursor
records what it is given, and identifier quoting is Postgres' own rule.

Run: & .\.venv\Scripts\python.exe -m pytest tests/unit/notion/test_notion_sync_sql.py -q
"""

from __future__ import annotations

import unittest
from unittest import mock

from psycopg2 import sql

from tools.reporting.notion import notion_supabase_sync as nss

HOSTILE = 'x" text; drop table posts; --'
ROWS = [{"notion_id": "p1", HOSTILE: "v"}]


def _quote(name, _context):
    return '"' + name.replace('"', '""') + '"'


def _run(method: str, fetchone=None, fetchall=()) -> list[str]:
    cursor = mock.MagicMock()
    cursor.fetchone.return_value = fetchone
    cursor.fetchall.return_value = list(fetchall)
    connection = mock.MagicMock()
    connection.cursor.return_value.__enter__.return_value = cursor
    getattr(object.__new__(nss.NotionSupabaseSync), method)(connection, "posts", ROWS)
    calls = cursor.execute.call_args_list + cursor.executemany.call_args_list
    with mock.patch.object(sql.ext, "quote_ident", _quote):
        return [c.args[0].as_string(None) for c in calls if isinstance(c.args[0], sql.Composable)]


class SyncSqlTest(unittest.TestCase):
    quoted = '"x"" text; drop table posts; --"'

    def test_create_table_and_index(self):
        create, index = _run("_create_or_alter_table", fetchone=(False,))
        self.assertIn('CREATE TABLE "posts" (', create)
        self.assertIn(f"{self.quoted} text", create)
        self.assertIn("PRIMARY KEY (notion_id)", create)
        self.assertEqual(index, 'CREATE INDEX "idx_posts_last_edited" ON "posts" (last_edited_time);')

    def test_add_column(self):
        existing = [(c,) for c in ("notion_id", "created_time", "last_edited_time", "archived", "notion_data_jsonb")]
        statements = _run("_create_or_alter_table", fetchone=(True,), fetchall=existing)
        self.assertEqual(statements, [f'ALTER TABLE "posts" ADD COLUMN {self.quoted} text;'])

    def test_upsert(self):
        statements = _run("_upsert_rows")
        self.assertEqual(statements, [
            f'INSERT INTO "posts" ("notion_id", {self.quoted}) VALUES (%s, %s) '
            f"ON CONFLICT (notion_id) DO UPDATE SET {self.quoted} = EXCLUDED.{self.quoted};"
        ])


if __name__ == "__main__":
    unittest.main()
