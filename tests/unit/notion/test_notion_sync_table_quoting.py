r"""The table name in the last-sync query is quoted as an identifier.

The name comes from the configuration and an identifier cannot be bound, so it
must reach the driver as ``sql.Identifier``, never spliced into the SQL text.

No network, no database: the connection is a fake that records the queries.

Run: & .\.venv\Scripts\python.exe -m pytest tests/unit/notion/test_notion_sync_table_quoting.py -q
"""

from __future__ import annotations

import unittest
from unittest import mock

from psycopg2 import sql

from tools.reporting.notion import notion_supabase_sync as nss


class LastSyncQueryTests(unittest.TestCase):
    def test_table_name_is_an_identifier_not_query_text(self):
        table_name = 'posts" WHERE false --'
        cursor = mock.MagicMock()
        cursor.fetchone.side_effect = [(True,), (None,)]
        connection = mock.MagicMock()
        connection.cursor.return_value.__enter__.return_value = cursor
        syncer = object.__new__(nss.NotionSupabaseSync)

        self.assertIsNone(syncer._get_last_sync_time(connection, table_name))

        query = cursor.execute.call_args_list[-1].args[0]
        self.assertIsInstance(query, sql.Composed)
        self.assertIn(sql.Identifier(table_name), query.seq)


if __name__ == "__main__":
    unittest.main()
