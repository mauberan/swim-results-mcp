"""The guard in front of query_sql, and how inputs are read. No database needed."""
import unittest

from mcp.server.mcpserver.exceptions import ToolError

import db


class SqlGuardTest(unittest.TestCase):
    def test_allows_select(self):
        self.assertEqual(db.checked_select(" SELECT 1; "), "SELECT 1")
        db.checked_select("WITH a AS (SELECT 1) SELECT * FROM a")
        db.checked_select("SELECT * FROM v_swims WHERE competition = 'please update; delete'".replace(";", ""))

    def test_refuses_the_rest(self):
        for sql in ["DELETE FROM results", "SELECT 1; SELECT 2", "SELECT pg_sleep(10)",
                    "WITH x AS (DELETE FROM results RETURNING 1) SELECT * FROM x", "SET ROLE swim", ""]:
            with self.assertRaises(ToolError, msg=sql):
                db.checked_select(sql)


class InputTest(unittest.TestCase):
    def test_aliases(self):
        self.assertEqual(db.stroke("Freestyle"), "free")
        self.assertEqual([db.course(c) for c in ("25", "LCM", "scy")], ["SC", "LC", "SCY"])
        self.assertEqual(db.gender("girls"), "F")
        with self.assertRaises(ToolError):
            db.stroke("crawl")


if __name__ == "__main__":
    unittest.main()
