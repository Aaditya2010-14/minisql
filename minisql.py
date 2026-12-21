"""minisql: SQL for any CSV file or web server log on your laptop. Standard library only.

A .log file is read as a web server access log (Common or Combined Log Format) with columns
ip, time, method, path, status, bytes, referrer, agent; time sorts as YYYY-MM-DD HH:MM:SS.

Usage:  python minisql.py                  interactive prompt
        python minisql.py "SELECT ..."     run one query and exit

SQL:    SELECT item [AS name], ... | * FROM table | 'path/to/file.csv'
          [WHERE condition] [GROUP BY col, ...] [ORDER BY col [ASC|DESC], ...] [LIMIT n]
        item: a column, or COUNT(*), COUNT(col), SUM, AVG, MIN, MAX(col)
        condition: = != < > <= >= LIKE (% any text, _ one character),
          combined with AND, OR, NOT and (...)
        "double quotes" name a column with spaces or a keyword name, e.g. "first name"
Prompt: .tables [folder]   .help   .quit
"""
import csv
import datetime
import difflib
import operator
import os
import re
import statistics
import sys

KEYWORDS = ["SELECT", "FROM", "WHERE", "AND", "OR", "NOT", "LIKE",
            "GROUP", "ORDER", "BY", "ASC", "DESC", "LIMIT", "AS"]
# "Double quotes" name a column with spaces or a keyword name; it is never read as a keyword.
TOKEN_RE = re.compile(r"\s*(?:(?P<num>-?\d+(?:\.\d+)?)|(?P<str>'(?:[^']|'')*')"
                      r"|(?P<qname>\"[^\"]*\")|(?P<name>[^\W\d][\w.]*)"
                      r"|(?P<sym><=|>=|!=|<>|[=<>(),*;])|(?P<bad>\S))")
NUMBER_RE = re.compile(r"-?(0|[1-9]\d*)(\.\d+)?")  # Leading zeros mean an ID or code: keep text.
LOG_RE = re.compile(r'(\S+) \S+ \S+ \[([^\]]+)\] "(\S+) (\S+)[^"]*" (\d{3}) (\S+)'
                    r'(?: "((?:[^"\\]|\\.)*)" "((?:[^"\\]|\\.)*)")?')  # Agents may hold \" escapes.
LOG_COLUMNS = ["ip", "time", "method", "path", "status", "bytes", "referrer", "agent"]


def like(text, pattern):
    """SQL LIKE: % matches any run of characters and _ matches exactly one."""
    regex = re.escape(str(pattern)).replace("%", ".*").replace("_", ".")
    return re.fullmatch(regex, str(text), re.DOTALL) is not None


COMPARE = {"=": operator.eq, "!=": operator.ne, "<>": operator.ne, "<": operator.lt,
           ">": operator.gt, "<=": operator.le, ">=": operator.ge, "LIKE": like}
AGGREGATES = {"COUNT": len, "SUM": sum, "AVG": statistics.fmean, "MIN": min, "MAX": max}


class SQLError(Exception):
    """A problem the user can fix; run() prints it as one line."""


def suggest(word, options, fallback=""):
    """Return a ' Did you mean ...?' hint when word is close to an option, else the fallback."""
    close = difflib.get_close_matches(word, options, n=1)
    return " Did you mean '%s'?" % close[0] if close and close[0] != word else fallback


def to_number(text):
    """Turn numeric text into an int or float."""
    return float(text) if "." in text else int(text)


# ---- Stage 1: tokenize: text -> list of (kind, value) ---------------------------------

def tokenize(text):
    """Split a query into (kind, value) tokens: num, str, name or sym."""
    tokens = []
    # PowerShell puts an invisible byte-order mark in front of text piped into Python.
    for match in TOKEN_RE.finditer(text.lstrip("\ufeff")):
        kind, value = match.lastgroup, match.group(match.lastgroup)
        if kind == "bad" and value == "'":
            raise SQLError("Unclosed quote.")
        if kind == "bad":
            hint = " File paths need 'single quotes'." if value in "/\\:~" else ""
            raise SQLError("Unexpected '%s'.%s" % (value, hint))
        if kind == "num":
            value = to_number(value)
        if kind in ("str", "qname"):
            value = value[1:-1].replace("''", "'")
        tokens.append((kind, value))
    return tokens


# ---- Stage 2: parse: tokens -> statement dict and expression tuples --------------------
# Expressions are tuples: ("lit", value), ("col", name) or ("op", OPERATOR, operand, ...).

def accept(tokens, *words):
    """Consume and return the next token if it is one of words (keywords ignore case)."""
    if tokens and tokens[0][0] in ("name", "sym") and tokens[0][1].upper() in words:
        return tokens.pop(0)[1].upper()
    return None


def expect(tokens, what, kinds=(), hint=""):
    """Consume the word what, or a token of one of kinds, or fail naming what was found."""
    if tokens and tokens[0][0] in kinds:
        return tokens.pop(0)[1]
    if not kinds and accept(tokens, what):
        return what
    found = "'%s'." % tokens[0][1] if tokens else "the end of the query."
    is_word = tokens and tokens[0][0] != "sym" and str(tokens[0][1]).upper() not in KEYWORDS
    hint = suggest(str(tokens[0][1]).upper(), [what] if hint else KEYWORDS, hint) if is_word else ""
    raise SQLError("Expected %s but found %s%s" % (what, found, hint))


def parse(text):
    """Turn query text into a statement dict; the parser never touches files."""
    tokens = tokenize(text)
    expect(tokens, "SELECT")
    statement = {"items": None, "where": None, "limit": None}
    if not accept(tokens, "*"):
        statement["items"] = parse_list(tokens, parse_item)
    expect(tokens, "FROM", hint=" Missing a comma between columns?")
    statement["source"] = expect(tokens, "a table name or quoted path", ("name", "str"))
    if accept(tokens, "WHERE"):
        statement["where"] = parse_expr(tokens)
    statement["group"] = parse_list(tokens, parse_term, "GROUP")
    statement["order"] = parse_list(tokens, parse_order_item, "ORDER")
    if accept(tokens, "LIMIT"):
        statement["limit"] = expect(tokens, "a number", ("num",))
        if not isinstance(statement["limit"], int) or statement["limit"] < 0:
            raise SQLError("LIMIT needs a whole number of 0 or more.")
    accept(tokens, ";")
    if tokens:
        expect(tokens, "the end of the query", ("end",))
    return statement


def parse_list(tokens, parse_one, keyword=None):
    """Parse 'item, item, ...'; with a keyword, only after 'keyword BY', else return []."""
    if keyword and not accept(tokens, keyword):
        return []
    if keyword:
        expect(tokens, "BY")
    items = [parse_one(tokens)]
    while accept(tokens, ","):
        items.append(parse_one(tokens))
    return items


def parse_expr(tokens, level=0):
    """Parse OR, then AND, then NOT, then comparisons, each binding tighter than the last."""
    if level == 2:
        if accept(tokens, "NOT"):
            return ("op", "NOT", parse_expr(tokens, 2))
        left = parse_term(tokens)
        op = accept(tokens, *COMPARE)
        return ("op", op, left, parse_term(tokens)) if op else left
    word = ("OR", "AND")[level]
    expr = parse_expr(tokens, level + 1)
    while accept(tokens, word):
        expr = ("op", word, expr, parse_expr(tokens, level + 1))
    return expr


def parse_item(tokens):
    """Parse one SELECT item into (expression, heading), using AS for the heading if given."""
    expr = parse_expr(tokens)
    if accept(tokens, "AS"):
        return expr, expect(tokens, "a column alias", ("name", "qname"))
    return expr, label_of(expr)


def label_of(expr):
    """Default heading for an item: the column name, or e.g. COUNT(*) for an aggregate."""
    if expr[0] == "agg":
        return "%s(%s)" % (expr[1], label_of(expr[2]))
    return str(expr[1])


def parse_order_item(tokens):
    """Parse one ORDER BY entry into (expression, descending)."""
    return parse_term(tokens), accept(tokens, "ASC", "DESC") == "DESC"


def parse_term(tokens):
    """Parse a literal, a column name or a condition in parentheses."""
    if accept(tokens, "("):
        expr = parse_expr(tokens)
        expect(tokens, ")")
        return expr
    if tokens and tokens[0][0] in ("num", "str"):
        return ("lit", tokens.pop(0)[1])
    name = expect(tokens, "a column name", ("name", "qname"))
    if name.upper() in AGGREGATES and accept(tokens, "("):
        arg = ("lit", "*") if accept(tokens, "*") else parse_expr(tokens)
        expect(tokens, ")")
        return ("agg", name.upper(), arg)
    return ("col", name)


# ---- Stage 3: load: file -> {"name", "columns", "rows"} with typed values --------------

def load_table(name):
    """Find a table's file, expanding ~ and accepting either slash, and read it."""
    path = os.path.expanduser(name.replace("\\", "/"))
    if not os.path.splitext(path)[1]:
        path += ".csv"
    if not os.path.isfile(path):
        folder = os.path.dirname(path) or "."
        options = data_files(folder) if os.path.isdir(folder) else []
        options += [os.path.splitext(option)[0] for option in options]
        raise SQLError("No table or file named '%s'.%s" % (name, suggest(name, options)))
    if path.lower().endswith(".log"):
        columns, rows, skipped = read_log(path)
    else:
        columns, rows, skipped = read_csv(path) + (0,)
    infer_types(rows, len(columns))
    return {"name": name, "columns": columns, "rows": rows, "skipped": skipped}


def read_csv(path):
    """Read a CSV as UTF-8, falling back to latin-1 for old exports that are not valid UTF-8."""
    try:
        records = read_records(path, "utf-8-sig")
    except UnicodeDecodeError:
        records = read_records(path, "latin-1")  # Every byte is valid latin-1, so this cannot fail.
    if not records:
        raise SQLError("File '%s' is empty." % path)
    # Blank headers become col1, col2... and repeats get _2, _3, so every column can be named.
    columns, seen = [], []
    for index, header in enumerate(records[0], start=1):
        base = header.strip() or "col%d" % index
        seen.append(base.lower())
        count = seen.count(base.lower())
        columns.append(base if count == 1 else "%s_%d" % (base, count))
    for number, record in enumerate(records[1:], start=2):
        if len(record) != len(columns):
            message = "Row %d of '%s' has %d fields, not %d."
            raise SQLError(message % (number, path, len(record), len(columns)))
    return columns, [[cell if cell != "" else None for cell in record] for record in records[1:]]


def read_records(path, encoding):
    """Read non-blank CSV records; utf-8-sig drops the invisible marker Excel puts first."""
    with open(path, newline="", encoding=encoding) as handle:
        return [record for record in csv.reader(handle) if record]


def read_log(path):
    """Read a web server access log; lines that do not match are skipped and counted."""
    with open(path, encoding="utf-8", errors="replace") as handle:
        lines = [line for line in handle if line.strip()]
    rows = []
    for line in lines:
        match = LOG_RE.match(line)
        stamp = log_time(match.group(2)) if match else None
        if stamp:
            values = [None if value in (None, "-") else value for value in match.groups()]
            rows.append(values[:1] + [stamp] + values[2:])
    return LOG_COLUMNS, rows, len(lines) - len(rows)


def log_time(text):
    """Turn '18/Dec/2026:21:05:01 +0000' into '2026-12-18 21:05:01', which sorts in time order."""
    try:
        return datetime.datetime.strptime(text[:20], "%d/%b/%Y:%H:%M:%S").isoformat(" ")
    except ValueError:
        return None


def infer_types(rows, width):
    """Make a column numeric only if every non-empty value in it is a number.

    Types are decided per column, not per cell, so one stray word keeps a whole column text
    and a column never ends up half numbers, half strings.
    """
    for index in range(width):
        values = [row[index] for row in rows if row[index] is not None]
        if values and all(NUMBER_RE.fullmatch(value.strip()) for value in values):
            for row in rows:
                if row[index] is not None:
                    row[index] = to_number(row[index].strip())


# ---- Stage 4: execute: statement -> (columns, rows, note) ------------------------------

def execute(statement):
    """Run a parsed SELECT and return (columns, rows, note); never prints."""
    table = load_table(statement["source"])
    columns = table["columns"]
    items = statement["items"] or [(("col", name), name) for name in columns]
    exprs = [expr for expr, _ in items]
    labels = [label for _, label in items]
    where = statement["where"] or ("lit", True)
    # Output values are appended to each source row, so ORDER BY can name either kind of column.
    wide = columns + labels
    # ORDER BY COUNT(*) sorts by the matching output column, since sorting has no group to count.
    order = [(("col", labels[exprs.index(expr)]) if expr in exprs else expr, descending)
             for expr, descending in statement["order"]]
    # One pass over a row of NULLs resolves every column name, so typos fail even on empty tables.
    dummy = [None] * len(wide)
    evaluate(where, dummy, wide, [dummy], " Text values need 'single quotes'.")
    for expr in exprs + statement["group"] + [expr for expr, _ in order]:
        evaluate(expr, dummy, wide, [dummy])
    rows_kept = [row for row in table["rows"] if evaluate(where, row, columns)]
    rows = []
    for group in group_rows(rows_kept, statement["group"], columns, exprs):
        # An empty group (aggregates over no rows) shows NULL for its plain columns.
        first = group[0] if group else [None] * len(columns)
        rows.append(first + [evaluate(expr, first, columns, group) for expr in exprs])
    # Stable sorts applied from the last key to the first give a correct multi-column order.
    for expr, descending in reversed(order):
        rows.sort(key=lambda row: sort_key(evaluate(expr, row, wide), descending),
                  reverse=descending)
    result = [row[len(columns):] for row in rows[:statement["limit"]]]
    skipped = ", %d malformed lines skipped" % table["skipped"] if table["skipped"] else ""
    return labels, result, "from %s%s" % (table["name"], skipped)


def group_rows(rows, keys, columns, exprs):
    """Split rows into groups by the GROUP BY keys; plain queries make one group per row."""
    if not keys and not any(expr[0] == "agg" for expr in exprs):
        return [[row] for row in rows]
    groups = {}
    for row in rows:
        groups.setdefault(tuple(evaluate(key, row, columns) for key in keys), []).append(row)
    # Aggregates without GROUP BY still give one row (COUNT(*) is 0), even for an empty table.
    return list(groups.values()) or ([] if keys else [[]])


def aggregate(name, values):
    """Apply COUNT, SUM, AVG, MIN or MAX to a group's values, ignoring NULLs as SQL does."""
    values = [value for value in values if value is not None]
    if name in ("SUM", "AVG") and any(isinstance(value, str) for value in values):
        raise SQLError("%s needs a numeric column." % name)
    return AGGREGATES[name](values) if values or name == "COUNT" else None


def sort_key(value, descending):
    """Sort NULLs after every real value in either direction, instead of failing to compare."""
    return ((value is None) != descending, 0 if value is None else value)


def evaluate(expr, row, columns, group=(), hint=""):
    """Compute any expression tuple against one row; aggregates use the row's whole group."""
    if expr[0] == "lit":
        return expr[1]
    if expr[0] == "col":
        lowered = [name.lower() for name in columns]
        if expr[1].lower() not in lowered:
            raise SQLError("Unknown column '%s'.%s" % (expr[1], suggest(expr[1], columns, hint)))
        return row[lowered.index(expr[1].lower())]
    if expr[0] == "agg":
        return aggregate(expr[1], [evaluate(expr[2], member, columns) for member in group])
    args = [evaluate(arg, row, columns, hint=hint) for arg in expr[2:]]
    # SQL logic has three values: a comparison with NULL is unknown (None), not false.
    if expr[1] == "NOT":
        return None if args[0] is None else not args[0]
    if expr[1] in ("AND", "OR"):
        decisive = expr[1] == "OR"  # One true value decides OR; one false value decides AND.
        if decisive in [bool(arg) for arg in args if arg is not None]:
            return decisive
        return None if None in args else not decisive
    if None in args:
        return None
    if expr[1] != "LIKE" and isinstance(args[0], str) != isinstance(args[1], str):
        raise SQLError("Cannot compare text with a number (%.40r and %.40r)." % tuple(args))
    return COMPARE[expr[1]](*args)


# ---- Stage 5: render: rows -> aligned text table ---------------------------------------

def render(columns, rows, note):
    """Format results as an aligned text table with a row-count footer."""
    cells = [[format_cell(value) for value in row] for row in rows]
    widths = [max([len(name)] + [len(row[i]) for row in cells]) for i, name in enumerate(columns)]
    lines = [" | ".join(name.ljust(width) for name, width in zip(columns, widths)).rstrip()]
    lines.append("-+-".join("-" * width for width in widths))
    for values, texts in zip(rows, cells):
        padded = [text.rjust(width) if isinstance(value, (int, float)) else text.ljust(width)
                  for value, text, width in zip(values, texts, widths)]
        lines.append(" | ".join(padded).rstrip())
    lines.append("(%d row%s %s)" % (len(rows), "" if len(rows) == 1 else "s", note))
    return "\n".join(lines)


def format_cell(value):
    """Show NULL as blank, numbers without float noise or .0, and long text cut short."""
    if value is None:
        return ""
    if isinstance(value, float):
        return "%.12g" % value
    text = " ".join(str(value).split())
    return text[:37] + "..." if len(text) > 40 else text


# ---- Stage 6: main: the only place errors are caught and printed -----------------------

def show_help(unused_argument):
    """The .help command: the module docstring doubles as the help text."""
    return __doc__.strip()


def data_files(folder):
    """List the files in folder that minisql can query."""
    return sorted(name for name in os.listdir(folder) if name.lower().endswith((".csv", ".log")))


def show_tables(folder):
    """The .tables command: list the data files in a folder."""
    return "\n".join(data_files(os.path.expanduser(folder or ".")))


COMMANDS = {".help": show_help, ".tables": show_tables}


def run(text):
    """Run one line, a dot command or SQL, and return (text to print, succeeded)."""
    try:
        if text.startswith("."):
            name, _, arg = text.partition(" ")
            if name not in COMMANDS:
                raise SQLError("Unknown command '%s'.%s" % (name, suggest(name, list(COMMANDS))))
            return COMMANDS[name](arg.strip()), True
        return render(*execute(parse(text))), True
    except SQLError as error:
        return "Error: %s" % error, False
    except RecursionError:
        return "Error: the query is nested too deeply.", False
    except OSError as error:
        return "Error: cannot read '%s': %s." % (error.filename, error.strerror), False
    except Exception as error:  # Last-resort guard: a traceback must never reach the user.
        return "Error: unexpected problem (%s: %s)." % (type(error).__name__, error), False


def main(argv):
    """Run one-shot mode when a query is given, otherwise the interactive prompt."""
    # Windows consoles cannot print every character; show '?' instead of crashing on output.
    sys.stdout.reconfigure(errors="replace")
    try:
        if argv:
            print(run(" ".join(argv))[0])
            return
        line = input("minisql> ").strip()
        while line != ".quit":
            if line:
                print(run(line)[0])
            line = input("minisql> ").strip()
    except (EOFError, KeyboardInterrupt):
        print()


if __name__ == "__main__":
    main(sys.argv[1:])
