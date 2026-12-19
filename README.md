# minisql

**Discipline: Sprint, 300 lines, standard library only.**

SQL for any CSV file or web server access log on your laptop: one Python file, nothing to install, no import step.

## Run it

You need Python 3.8 or later on Windows, macOS or Linux. There is nothing to install.

```
git clone https://github.com/Aaditya2010-14/minisql.git
cd minisql/samples
python ../minisql.py "SELECT * FROM students ORDER BY marks DESC LIMIT 5"
python ../minisql.py              # interactive prompt: .tables, .help, .quit
```

On macOS and Linux, use `python3` if `python` is not Python 3.

Run the tests from the repository root:

```
python -m unittest
```

**Line count:** the organisers' `sprint_count.py` reports **297 / 300** for `minisql.py`, the only source file. The counter is not committed; it is listed in `.gitignore`, so it never counts as one of our files.

## Ten queries to try (run them from `samples/`)

```
python ../minisql.py "SELECT * FROM students ORDER BY marks DESC LIMIT 5"
python ../minisql.py "SELECT city, COUNT(*) AS students, AVG(marks) AS average FROM students GROUP BY city ORDER BY average DESC"
python ../minisql.py "SELECT name, marks FROM students WHERE (city = 'Pune' OR city = 'Mumbai') AND NOT marks < 60"
python ../minisql.py "SELECT name FROM students WHERE name LIKE 'A%'"
python ../minisql.py "SELECT country, COUNT(*) AS orders, SUM(amount) AS total FROM orders_eu GROUP BY country ORDER BY total DESC"
python ../minisql.py "SELECT status, COUNT(*) AS hits FROM 'access.log' GROUP BY status ORDER BY hits DESC"
python ../minisql.py "SELECT path, COUNT(*) AS errors FROM 'access.log' WHERE status >= 500 GROUP BY path ORDER BY errors DESC"
python ../minisql.py "SELECT ip, COUNT(*) AS requests, SUM(bytes) AS bytes FROM 'access.log' GROUP BY ip ORDER BY requests DESC LIMIT 3"
python ../minisql.py "SELECT time, method, path FROM 'access.log' WHERE status = 500 AND time >= '2026-12-19 12:00:00' ORDER BY time LIMIT 5"
python ../minisql.py "SELECT nmae FROM students"
```

The first gives:

```
id | name  | city   | marks
---+-------+--------+------
11 | Rohan | Pune   |    89
17 | Dev   | Mumbai |    88
 2 | Ravi  | Pune   |    85
14 | Neha  | Pune   |    85
 1 | Asha  | Mumbai |    76
(5 rows from students)
```

The last one shows the error style: `Error: Unknown column 'nmae'. Did you mean 'name'?`

## What it supports

- **Tables are files.** `FROM students` reads `students.csv` in the current folder. `FROM 'data/x.csv'`, `FROM '~/Downloads/orders.csv'` and `FROM 'C:\Users\me\report.csv'` read any path, with `~` expanded and `/` or `\` accepted. Paths that contain `/`, `\` or `:` need single quotes.
- **Web server logs.** `FROM 'access.log'` (any `.log` file) reads Common or Combined Log Format.
  - The columns are `ip, time, method, path, status, bytes, referrer, agent`.
  - `time` becomes `YYYY-MM-DD HH:MM:SS`, so it sorts and compares in time order.
  - Lines that don't parse are skipped and counted in the footer.
- **SQL:**
  - `SELECT col, ... | *` with `AS` column names
  - `WHERE` with `= != <> < > <= >=`, `LIKE` (`%`, `_`), `AND`, `OR`, `NOT` and parentheses
  - `GROUP BY`, with `COUNT(*)`, `COUNT(col)`, `SUM`, `AVG`, `MIN` and `MAX`
  - `ORDER BY col [ASC|DESC], ...` (by a column, an alias or an aggregate)
  - `LIMIT n`
  - Keywords ignore case, strings use single quotes, and a trailing `;` is optional.
  - Column names with spaces or keyword names go in double quotes: `SELECT "first name", "order" FROM t`.
- **Types are per column.** A column is numeric when every non-empty value is a plain number; otherwise it is text. Values with leading zeros (`007`), `1e5`, `nan` and `1,000` count as text. Empty cells are NULL.
- **NULL follows SQL rules.** A comparison with NULL is unknown, so `NOT marks > 60` does not return rows where `marks` is empty.
- **Messy CSVs.** The Excel byte-order mark is handled, and files that aren't valid UTF-8 are read as latin-1. Blank headers become `col1`, `col2` and repeated headers get `_2`, `_3`.
- **Errors never crash.** Every problem is one plain line, with "did you mean" for misspelled keywords, columns, tables and commands.

**Known limits:**
- Whole files are loaded into memory.
- Files must be comma-separated; semicolon and tab separators aren't detected.
- `=` compares text exactly and `LIKE` is case-sensitive.
- There are no joins, writes, subqueries, `DISTINCT`, `HAVING` or `IS NULL`.
- Excel, Word and PDF files aren't supported.
- Comparing a text column with a number is an error rather than a silent false.
- Aggregates cannot be nested: `MAX(COUNT(*))` is not rejected and gives a meaningless result.
- `ORDER BY 1` (sorting by column position) is not supported: the number is treated as a constant, so the rows stay unsorted. Name the column instead.
- Log times keep the server's local time; the timezone offset is ignored.

## Key decisions

- **Why CSV and logs:** they are the two plain-text tables almost everyone has on their laptop. Access logs are the headline feature: questions such as "which pages fail most" normally need `awk` or a log tool, and here they are one SQL line.
- **Why not Excel and Word:** we built Excel first-sheet support on a branch. It came to 311 lines, so we deleted it rather than go over 300 or compress the code. Word tables were cut for the same reason.
- **Why not PDF:** a PDF stores drawing instructions, not tables, and reliable extraction is far beyond 300 lines.
- **Why per-column typing:** values are typed per column, not per cell, so a column of numbers sorts as numbers. One stray value can't make a column half text and half numbers, and codes with leading zeros like `007` stay text.
- **What was cut to stay under 300 lines:**
  - INNER and LEFT JOIN, and table aliases
  - INSERT, UPDATE and DELETE
  - Excel and Word files
  - subqueries
  - separator sniffing
  - `--full` output
- **How it fits:** a straight pipeline of tokenize, parse, load, execute, render, plus `main`. Expressions are plain tuples evaluated by one recursive `evaluate()`. Operators and dot-commands are dict lookups.

## How AI tools were used

Claude Code wrote the code from our written spec, inside the hackathon window. We set the scope and line budget, made every cut decision (see the commit history), reviewed every commit and can explain every part. `EXPLANATION.md` is the walkthrough we use for that.

## Demo video

Demo video: _link to be added by the team_

See `DEMO.md` for the 60-second demo script.
