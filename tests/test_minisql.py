"""Tests for minisql. Run from the repository root with: python -m unittest"""
import os
import unittest
from unittest import mock

import minisql

FIXTURES = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures")


class MiniSQLTest(unittest.TestCase):
    """Runs queries from inside tests/fixtures so bare table names resolve."""

    def setUp(self):
        self.old_dir = os.getcwd()
        os.chdir(FIXTURES)

    def tearDown(self):
        os.chdir(self.old_dir)

    def query(self, sql):
        """Return (columns, rows) for a query."""
        columns, rows, _ = minisql.execute(minisql.parse(sql))
        return columns, rows

    def rows(self, sql):
        return self.query(sql)[1]

    def error(self, sql, expected):
        """Assert that sql fails with a one-line message containing expected."""
        output, ok = minisql.run(sql)
        self.assertFalse(ok, output)
        self.assertIn(expected, output)
        self.assertNotIn("\n", output)
        self.assertNotIn("unexpected problem", output)


class CoreTest(MiniSQLTest):

    def test_select_columns(self):
        self.assertEqual(self.rows("SELECT name, marks FROM students")[:2], [["Asha", 91], ["Ravi", 45]])

    def test_select_star_and_bom_header(self):
        columns, rows = self.query("SELECT * FROM students")
        self.assertEqual(columns, ["id", "name", "city", "marks"])
        self.assertEqual(len(rows), 5)

    def test_quoted_path_and_semicolon(self):
        path = os.path.join(FIXTURES, "students.csv").replace(os.sep, "\\")
        self.assertEqual(self.rows("select id from '%s';" % path)[0], [1])

    def test_types_and_nulls(self):
        self.assertEqual(self.rows("SELECT marks FROM students")[3], [None])

    def test_empty_table(self):
        self.assertEqual(self.query("SELECT a FROM empty"), (["a"], []))

    def test_render_aligns_numbers_and_nulls(self):
        output = minisql.run("SELECT name, marks FROM students")[0]
        lines = output.splitlines()
        self.assertEqual(lines[0], "name  | marks")
        self.assertEqual(lines[2], "Asha  |    91")
        self.assertEqual(lines[5], "arjun |")
        self.assertEqual(lines[-1], "(5 rows from students)")

    def test_format_cell(self):
        self.assertEqual(minisql.format_cell(1234.5000000001), "1234.5")
        self.assertEqual(minisql.format_cell(3.0), "3")
        self.assertEqual(minisql.format_cell("a\n  b"), "a b")
        self.assertEqual(minisql.format_cell("x" * 50), "x" * 37 + "...")

    def test_dot_commands(self):
        self.assertIn("students.csv", minisql.run(".tables")[0])
        self.assertIn("SELECT", minisql.run(".help")[0])

    def test_keyword_typo_hint(self):
        self.error("SELECT name FORM students", "Did you mean 'FROM'?")

    def test_did_you_mean(self):
        self.error("SELECT nmae FROM students", "Unknown column 'nmae'. Did you mean 'name'?")
        self.error("SELECT * FROM studnets", "Did you mean 'students'?")
        self.error("SELECT * FROM 'acess.log'", "Did you mean 'access.log'?")
        self.error("SELECT * FROM 'no/such/dir/x.csv'", "No table or file")
        self.error("SELECT name FROM students WHER marks > 1", "Did you mean 'WHERE'?")
        self.error(".tabels", "Did you mean '.tables'?")

    def test_tables_lists_logs(self):
        self.assertIn("access.log", minisql.run(".tables")[0])

    def test_latin1_fallback(self):
        self.assertEqual(self.rows("SELECT name FROM latin1"), [["José"], ["Renée"]])

    def test_polish_errors(self):
        self.error("SELECT * FROM data/x.csv", "File paths need 'single quotes'")
        self.error("SELECT id FROM students WHERE " + "(" * 3000, "nested too deeply")

    def test_header_cleanup(self):
        columns, rows = self.query("SELECT * FROM headers")
        self.assertEqual(columns, ["city", "col2", "city_2", "City_3"])
        self.assertEqual(self.rows("SELECT city_2, col2 FROM headers"), [["Mumbai", "x"]])

    def test_ctrl_c_in_one_shot_mode_exits_quietly(self):
        with mock.patch.object(minisql, "run", side_effect=KeyboardInterrupt),                 mock.patch("builtins.print"):
            minisql.main(["SELECT * FROM students"])

    def test_leading_zeros_stay_text(self):
        self.assertEqual(self.rows("SELECT code FROM codes"), [["007"], ["012"], ["0"]])
        self.assertEqual(self.rows("SELECT n FROM codes WHERE n > 0.5"), [[1.5], [10]])

    def test_unicode_column_names(self):
        self.assertEqual(self.rows("SELECT Größe FROM unicode WHERE Ünit = 'kg'"), [[5]])

    def test_leading_byte_order_mark_is_ignored(self):
        self.assertEqual(self.rows("﻿SELECT id FROM students LIMIT 1"), [[1]])

    def test_no_hint_for_a_correct_keyword(self):
        output = minisql.run("SELECT * FROM students; SELECT * FROM students")[0]
        self.assertIn("found 'SELECT'.", output)
        self.assertNotIn("Did you mean", output)

    def test_help_ignores_its_argument(self):
        self.assertEqual(minisql.run(".help extra words"), minisql.run(".help"))

    def test_missing_comma_hint(self):
        hint = "Missing a comma between columns?"
        self.error("SELECT city count(*) FROM students", "Expected FROM but found 'count'. " + hint)
        self.error("SELECT name order_id FROM students", hint)
        self.error("SELECT name 'x' FROM students", hint)
        self.error("SELECT name FORM students", "Did you mean 'FROM'?")
        for sql in ("SELECT name", "SELECT name WHERE id = 1", "SELECT name ) FROM students"):
            self.assertNotIn("comma", minisql.run(sql)[0])

    def test_double_quoted_column_names(self):
        rows = self.rows('SELECT "first name", "order" AS "sort key" FROM spaced ORDER BY "order"')
        self.assertEqual(rows, [["Ravi", 1], ["Asha", 2]])
        self.assertEqual(self.query('SELECT "order" AS "sort key" FROM spaced')[0], ["sort key"])
        self.assertEqual(self.rows("SELECT \"first name\" FROM spaced WHERE \"order\" = 1"),
                         [["Ravi"]])

    def test_errors(self):
        self.error("SELECT name FROM 'oops", "Unclosed quote")
        self.error("SELECT name", "Expected FROM but found the end")
        self.error("SELECT name FROM students junk", "Expected the end of the query")
        self.error("SELECT name FROM nowhere", "No table or file")
        self.error("SELECT * FROM '.'", "No table or file")
        self.error("SELECT * FROM blank", "empty")
        self.error("SELECT * FROM ragged", "has 3 fields")
        self.error("SELECT nmae FROM students", "Unknown column 'nmae'")
        self.error("DROP students", "Expected SELECT")
        self.error(".bogus", "Unknown command")
        self.error("SELECT # FROM x", "Unexpected '#'")


class WhereTest(MiniSQLTest):

    def test_comparisons(self):
        self.assertEqual(self.rows("SELECT id FROM students WHERE marks >= 78"), [[1], [3]])
        self.assertEqual(self.rows("SELECT id FROM students WHERE city != 'Pune'"), [[2], [4], [5]])
        self.assertEqual(self.rows("SELECT id FROM students WHERE marks < 50"), [[2]])

    def test_boolean_logic(self):
        sql = ("SELECT name FROM students WHERE (city = 'Pune' OR city = 'Mumbai') "
               "AND NOT marks < 50")
        self.assertEqual(self.rows(sql), [["Asha"], ["Meera"], ["Kabir"]])

    def test_unquoted_text_hint(self):
        hint = "Text values need 'single quotes'."
        self.error("SELECT id FROM students WHERE city = mumbai", "column 'mumbai'. " + hint)
        self.error("SELECT id FROM students WHERE id = 1 AND NOT city = mumbai", hint)
        self.error("SELECT id FROM students WHERE nmae = 'x'", "Did you mean 'name'?")
        for sql in ("SELECT mumbai FROM students", "SELECT id FROM students ORDER BY mumbai"):
            self.assertNotIn("quotes", minisql.run(sql)[0])

    def test_null_logic_is_three_valued(self):
        self.assertEqual(self.rows("SELECT id FROM students WHERE NOT marks > 60"), [[2]])
        self.assertEqual(self.rows("SELECT id FROM students WHERE NOT (marks > 60 AND id > 3)"),
                         [[1], [2], [3]])
        self.assertEqual(self.rows("SELECT id FROM students WHERE marks > 1000 OR city = 'Delhi'"),
                         [[4]])
        self.assertEqual(self.rows("SELECT id FROM students WHERE NOT (marks < 0 OR id = 1)"),
                         [[2], [3], [5]])

    def test_text_equality_is_exact(self):
        self.assertEqual(self.rows("SELECT id FROM students WHERE city = 'pune'"), [])

    def test_like(self):
        self.assertEqual(self.rows("SELECT name FROM students WHERE name LIKE 'A%'"), [["Asha"]])
        self.assertEqual(self.rows("SELECT name FROM students WHERE name LIKE '_avi'"), [["Ravi"]])
        self.assertEqual(self.rows("SELECT id FROM students WHERE marks LIKE '9_'"), [[1]])
        self.assertEqual(self.rows("SELECT id FROM students WHERE name LIKE 'a.%'"), [])

    def test_long_values_are_cut_in_errors(self):
        output = minisql.run("SELECT id FROM students WHERE marks = '%s'" % ("x" * 100000))[0]
        self.assertIn("Cannot compare text with a number", output)
        self.assertLess(len(output), 200)

    def test_where_errors(self):
        self.error("SELECT id FROM students WHERE name > 5", "Cannot compare text with a number")
        self.error("SELECT id FROM students WHERE (marks > 5", "Expected )")
        self.error("SELECT a FROM empty WHERE nope = 1", "Unknown column 'nope'")


class OrderLimitTest(MiniSQLTest):

    def test_order_by_number_desc(self):
        self.assertEqual(self.rows("SELECT id FROM students ORDER BY marks DESC"),
                         [[1], [3], [5], [2], [4]])

    def test_order_by_several_columns(self):
        self.assertEqual(self.rows("SELECT id FROM students ORDER BY city, marks DESC"),
                         [[4], [5], [2], [1], [3]])

    def test_order_by_text_asc(self):
        self.assertEqual(self.rows("SELECT name FROM students ORDER BY name ASC")[0], ["Asha"])

    def test_limit(self):
        self.assertEqual(self.rows("SELECT id FROM students ORDER BY id DESC LIMIT 2"), [[5], [4]])
        self.assertEqual(self.rows("SELECT id FROM students LIMIT 0"), [])

    def test_order_limit_errors(self):
        self.error("SELECT id FROM students ORDER marks", "Expected BY")
        self.error("SELECT id FROM students ORDER BY nmae", "Unknown column")
        self.error("SELECT id FROM students LIMIT 2.5", "whole number")
        self.error("SELECT id FROM students LIMIT", "Expected a number")


class LogTest(MiniSQLTest):

    def test_log_columns_and_types(self):
        columns, rows = self.query("SELECT * FROM 'access.log'")
        self.assertEqual(columns, ["ip", "time", "method", "path", "status", "bytes",
                                   "referrer", "agent"])
        self.assertEqual(rows[0], ["10.0.0.1", "2026-12-18 21:05:01", "GET", "/index.html", 200,
                                   5120, None, "Mozilla/5.0"])

    def test_common_format_and_dash_bytes(self):
        self.assertEqual(self.rows("SELECT bytes, agent FROM 'access.log' WHERE status = 302"),
                         [[None, "curl/8.0"]])
        self.assertEqual(self.rows("SELECT path, agent FROM 'access.log' WHERE status = 404"),
                         [["/missing", None]])

    def test_time_sorts_and_compares(self):
        sql = "SELECT ip FROM 'access.log' WHERE time >= '2026-12-18 22:00:00' ORDER BY time DESC"
        self.assertEqual(self.rows(sql), [["10.0.0.3"], ["10.0.0.1"]])

    def test_escaped_quotes_in_agent(self):
        self.assertEqual(self.rows("SELECT ip, agent FROM 'quoted.log'"),
                         [["2001:db8::1", 'Mozilla \\"quoted\\" agent']])

    def test_malformed_lines_counted(self):
        output, ok = minisql.run("SELECT ip FROM 'access.log'")
        self.assertTrue(ok)
        self.assertIn("(4 rows from access.log, 2 malformed lines skipped)", output)


class GroupTest(MiniSQLTest):

    def test_group_by_count(self):
        self.assertEqual(self.rows("SELECT city, COUNT(*) FROM students GROUP BY city ORDER BY city"),
                         [["Delhi", 1], ["Mumbai", 2], ["Pune", 2]])

    def test_aggregates_skip_nulls(self):
        self.assertEqual(self.rows("SELECT COUNT(*), COUNT(marks), SUM(marks), MIN(marks), "
                                   "MAX(marks), AVG(marks) FROM students"),
                         [[5, 4, 276, 45, 91, 69.0]])

    def test_aliases_and_order_by_alias(self):
        columns, rows = self.query("SELECT city, COUNT(*) AS n FROM students "
                                   "GROUP BY city ORDER BY n DESC, city LIMIT 1")
        self.assertEqual(columns, ["city", "n"])
        self.assertEqual(rows, [["Mumbai", 2]])

    def test_order_by_aggregate(self):
        sql = "SELECT city, AVG(marks) FROM students GROUP BY city ORDER BY AVG(marks) DESC"
        self.assertEqual(self.rows(sql)[0], ["Pune", 84.5])

    def test_group_by_on_log(self):
        sql = "SELECT path, AVG(bytes) FROM 'access.log' GROUP BY path ORDER BY path"
        self.assertEqual(self.rows(sql), [["/index.html", 4960.0], ["/login", None],
                                          ["/missing", 210.0]])

    def test_empty_table_aggregates(self):
        self.assertEqual(self.rows("SELECT COUNT(*), SUM(a) FROM empty"), [[0, None]])
        self.assertEqual(self.rows("SELECT a, COUNT(*) FROM empty GROUP BY a"), [])

    def test_group_errors(self):
        self.error("SELECT SUM(name) FROM students", "SUM needs a numeric column")
        self.error("SELECT COUNT(nope) FROM students", "Unknown column 'nope'")
        self.error("SELECT city FROM students GROUP city", "Expected BY")
        self.error("SELECT COUNT(* FROM students", "Expected )")


class RepositoryTest(unittest.TestCase):

    def test_sample_files_are_present(self):
        """A '*.log' ignore rule once kept these out of git; a clone must have them."""
        root = os.path.dirname(FIXTURES)
        for path in ("fixtures/access.log", "../samples/access.log", "../samples/students.csv"):
            self.assertTrue(os.path.isfile(os.path.join(root, path)), path)


if __name__ == "__main__":
    unittest.main()
