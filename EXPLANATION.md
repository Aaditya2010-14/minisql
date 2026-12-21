# How minisql works

`minisql.py` is a straight pipeline of six stages. Each stage hands plain Python data (lists, tuples and dicts) to the next, and no stage does another stage's job:

```
text --tokenize--> tokens --parse--> statement --execute(load_table)--> (columns, rows, note) --render--> table text
                                        main() / run(): the only place errors are caught
```

## Walkthrough, with one query traced through every stage

Example, run from `samples/`:

```
SELECT path, COUNT(*) AS errors FROM 'access.log' WHERE status >= 500 GROUP BY path ORDER BY errors DESC LIMIT 2
```

### Top of file: constants

- **Regular expressions:**
  - `TOKEN_RE` recognises every token kind.
  - `NUMBER_RE` decides whether a cell is numeric. It rejects leading zeros, so codes like `007` stay text.
  - `LOG_RE` matches one access-log line.
- **Dicts that replace if/else chains:**
  - `COMPARE` maps `=`, `<`, `LIKE` and the other comparisons to functions, mostly from the `operator` module.
  - `AGGREGATES` maps `COUNT`, `SUM` and the others to `len`, `sum`, `statistics.fmean`, `min` and `max`.
- **`KEYWORDS`** is used only for "did you mean" hints.
- **`SQLError`** is the one exception type for problems the user can fix.

### Stage 1: tokenize(text)

The `TOKEN_RE` regex scans left to right and returns `(kind, value)` pairs. Numbers become `int` or `float`, and quoted strings lose their quotes. A `"double-quoted"` name becomes a `qname` token: a column name that is never mistaken for a keyword, so `"first name"` and `"order"` work. A leading byte-order mark, which PowerShell adds to piped text, is ignored. An unmatched `'` or a stray character raises `SQLError` straight away.

Trace (first tokens): `[("name","SELECT"), ("name","path"), ("sym",","), ("name","COUNT"), ("sym","("), ("sym","*"), ...]`. Keywords are left as names. The parser compares them without regard to case, so a column that happens to be called `count` still works.

### Stage 2: parse(text)

The token list itself is the parser's state, and each function pops what it understands from the front:
- `accept(tokens, *words)` takes a word if it is next.
- `expect(...)` demands one, and its error names what it found, with a keyword or missing-comma hint.

`parse` reads the clauses in SQL order and returns a dict. Expressions are tuples:
- `("lit", 500)` for a literal
- `("col", "status")` for a column
- `("op", ">=", left, right)` for an operator
- `("agg", "COUNT", ("lit", "*"))` for an aggregate

`parse_expr` handles precedence by level: OR is loosest, then AND, then NOT, then comparisons. `parse_term` reads a literal, a column, an aggregate call or a bracketed condition.

Trace:

```python
{"items": [(("col","path"), "path"), (("agg","COUNT",("lit","*")), "errors")],
 "source": "access.log", "where": ("op", ">=", ("col","status"), ("lit",500)),
 "group": [("col","path")], "order": [(("col","errors"), True)], "limit": 2}
```

### Stage 3: load_table(name)

`load_table` turns the name into a path: it expands `~`, accepts `\`, and adds `.csv` when there is no extension. If the file is missing, it suggests close names from the folder. It then picks a reader:
- `read_log` matches each line with `LOG_RE` and converts the time with `log_time`. It counts the lines that don't match.
- `read_csv` reads with `utf-8-sig` (which drops Excel's invisible marker) and falls back to latin-1. It also cleans the headers and checks every row has as many fields as the header.

Finally `infer_types` makes a column numeric only if every non-empty value is a number.

Trace: 200 rows of `[ip, time, method, path, status, bytes, referrer, agent]`, with `status` and `bytes` as numbers and 2 malformed lines skipped.

### Stage 4: execute(statement)

1. **Validate column names.** Evaluate every expression once against a row of NULLs. This catches a misspelled column even when the table is empty.
2. **WHERE.** Keep the rows where the condition is true.
3. **Group.** `group_rows` buckets rows by their GROUP BY values. A plain query is one group per row, so a single code path handles both.
4. **Compute the output.** For each group, the output values are appended to the group's first row. `evaluate` computes aggregates over the whole group through `aggregate`, which drops NULLs first.
5. **ORDER BY.** Run one stable sort per key, starting from the last key. `sort_key` keeps NULLs last in both directions. Because the output values are appended to the source row, ORDER BY can name a source column, an alias (`errors`) or an aggregate written out again.
6. **LIMIT, then cut each row back to the output columns.**

`evaluate(expr, row, columns, group, hint)` is the one recursive function for every expression kind. It uses SQL's three-valued logic: a comparison with NULL gives unknown (`None`), `NOT` of unknown stays unknown, one true value decides `OR` and one false value decides `AND`. WHERE keeps only rows that are definitely true. Text is never silently compared with a number. `hint` is extra advice for an unknown column; the WHERE check uses it to suggest quotes around text.

Trace: rows with status >= 500 are grouped by path, then counted, sorted by `errors` descending and cut to 2. The result is `(["path","errors"], [["/checkout",14], ["/static/logo.png",2]], "from access.log, 2 malformed lines skipped")`.

### Stage 5: render(columns, rows, note)

`format_cell` cleans each value:
- NULL becomes blank.
- Floats use 12 significant digits, so `3.0` shows as `3` and `0.1+0.2` as `0.3`.
- Whitespace collapses, and text over 40 characters becomes 37 plus `...`.

Numbers are right-aligned and text is left-aligned. A footer shows the row count and the note.

### Stage 6: run(text) and main(argv)

- **`run`** sends dot-commands through the `COMMANDS` dict and everything else through the pipeline. It is the only place exceptions are caught:
  - `SQLError` prints its own message.
  - `RecursionError` means the query is nested too deeply.
  - `OSError` prints a "cannot read" line.
  - A last-resort `Exception` guard makes sure a traceback never reaches the user.
- **`main`** does one-shot mode when there are arguments, and otherwise runs the prompt loop until `.quit`, Ctrl+D or Ctrl+C.

## Function reference

| Stage | Function | Inputs | Returns | Purpose |
|---|---|---|---|---|
| helpers | `like(text, pattern)` | value, LIKE pattern | bool | `%` and `_` matching through a regex |
| helpers | `suggest(word, options, fallback)` | word, candidates, other hint | str | " Did you mean 'x'?" or the fallback |
| helpers | `to_number(text)` | numeric text | int or float | number conversion |
| 1 tokenize | `tokenize(text)` | query text | list of (kind, value) | split the query into tokens |
| 2 parse | `accept(tokens, *words)` | tokens, words | word or None | take an optional keyword or symbol |
| 2 parse | `expect(tokens, what, kinds, hint)` | tokens, word or kinds, hint | value | take a required token or raise a helpful error |
| 2 parse | `parse(text)` | query text | statement dict | parse a whole SELECT |
| 2 parse | `parse_list(tokens, parse_one, keyword)` | tokens, item parser | list | comma lists, optionally after `GROUP BY` or `ORDER BY` |
| 2 parse | `parse_expr(tokens, level)` | tokens | expression tuple | OR, AND, NOT and comparisons with precedence |
| 2 parse | `parse_item(tokens)` | tokens | (expr, heading) | one SELECT item with optional AS |
| 2 parse | `label_of(expr)` | expression | str | default heading, such as `COUNT(*)` |
| 2 parse | `parse_order_item(tokens)` | tokens | (expr, descending) | one ORDER BY entry |
| 2 parse | `parse_term(tokens)` | tokens | expression tuple | literal, column, aggregate or (condition) |
| 3 load | `load_table(name)` | table name or path | table dict | find the file, choose a reader, type the values |
| 3 load | `read_csv(path)` | path | (columns, rows) | CSV with latin-1 fallback, header cleanup and width check |
| 3 load | `read_records(path, encoding)` | path, encoding | list of records | non-blank CSV records |
| 3 load | `read_log(path)` | path | (columns, rows, skipped) | parse an access log |
| 3 load | `log_time(text)` | log timestamp | str or None | convert to sortable `YYYY-MM-DD HH:MM:SS` |
| 3 load | `infer_types(rows, width)` | rows, column count | None (in place) | per-column number typing |
| 4 execute | `execute(statement)` | statement dict | (columns, rows, note) | run the SELECT |
| 4 execute | `group_rows(rows, keys, columns, exprs)` | rows, GROUP BY keys | list of groups | bucket rows for aggregates |
| 4 execute | `aggregate(name, values)` | function name, values | value | COUNT, SUM, AVG, MIN or MAX, ignoring NULLs |
| 4 execute | `sort_key(value, descending)` | value, direction | tuple | NULLs-last sort key |
| 4 execute | `evaluate(expr, row, columns, group, hint)` | expression, row, hint | value | compute any expression |
| 5 render | `render(columns, rows, note)` | result | str | aligned table with footer |
| 5 render | `format_cell(value)` | value | str | clean one cell for display |
| 6 main | `show_help(folder)` | ignored | str | `.help` (prints the module docstring) |
| 6 main | `data_files(folder)` | folder | list | queryable `.csv` and `.log` files |
| 6 main | `show_tables(folder)` | optional folder | str | `.tables` |
| 6 main | `run(text)` | input line | (text, ok) | run one line; the single error boundary |
| 6 main | `main(argv)` | arguments | None | one-shot mode or the interactive prompt |

## Command reference (run from `samples/`)

| Use | Command |
|---|---|
| Interactive prompt | `python ../minisql.py` |
| One-shot query | `python ../minisql.py "SELECT * FROM students"` |
| List tables | `.tables` (or `.tables some/folder`) at the prompt |
| Help | `.help` at the prompt |
| Quit | `.quit`, Ctrl+D or Ctrl+C |

One example per feature:

| Feature | Query |
|---|---|
| SELECT columns | `SELECT name, marks FROM students` |
| SELECT * | `SELECT * FROM students` |
| Quoted file path | `SELECT * FROM 'students.csv'` |
| Access log | `SELECT path, status, time FROM 'access.log' LIMIT 5` |
| WHERE comparisons | `SELECT name FROM students WHERE marks >= 80` |
| AND / OR / NOT, parentheses | `SELECT name FROM students WHERE (city = 'Pune' OR city = 'Mumbai') AND NOT marks < 60` |
| LIKE | `SELECT name FROM students WHERE name LIKE 'A%'` |
| ORDER BY several columns | `SELECT name, city, marks FROM students ORDER BY city, marks DESC` |
| LIMIT | `SELECT * FROM students LIMIT 3` |
| Trailing semicolon | `SELECT * FROM students;` |
| GROUP BY with COUNT | `SELECT city, COUNT(*) FROM students GROUP BY city` |
| SUM / AVG / MIN / MAX | `SELECT SUM(marks), AVG(marks), MIN(marks), MAX(marks) FROM students` |
| COUNT(col) skips NULLs | `SELECT COUNT(*), COUNT(marks) FROM students` |
| AS aliases, ORDER BY alias | `SELECT city, COUNT(*) AS n FROM students GROUP BY city ORDER BY n DESC` |
| Aggregates on a log | `SELECT path, AVG(bytes) FROM 'access.log' GROUP BY path` |
| Time range on a log | `SELECT time, path FROM 'access.log' WHERE time >= '2026-12-19 15:00:00' ORDER BY time` |
| latin-1 CSV | `SELECT customer, amount FROM orders_eu ORDER BY amount DESC LIMIT 3` |
| Did you mean | `SELECT nmae FROM students` |
