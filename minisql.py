"""minisql: SQL for any CSV file or web server log on your laptop. Standard library only.

Usage:  python minisql.py                  interactive prompt
        python minisql.py "SELECT ..."     run one query and exit (add --full for long values)

SQL:    SELECT col, ... | * FROM table | 'path/to/file.csv' [WHERE condition]
        condition: = != < > <= >=  combined with AND, OR, NOT and (...)
Prompt: .tables [folder]   .help   .quit
"""
import csv
import difflib
import operator
import os
import re
import sys

KEYWORDS = {"SELECT", "FROM", "WHERE", "AND", "OR", "NOT"}
TOKEN_RE = re.compile(r"\s*(?:(?P<num>-?\d+(?:\.\d+)?)|(?P<str>'(?:[^']|'')*')"
                      r"|(?P<name>[A-Za-z_][\w.]*)|(?P<sym><=|>=|!=|<>|[=<>(),*;])|(?P<bad>\S))")
NUMBER_RE = re.compile(r"-?\d+(\.\d+)?")
DATA_EXTENSIONS = (".csv",)
COMPARE = {"=": operator.eq, "!=": operator.ne, "<>": operator.ne, "<": operator.lt,
           ">": operator.gt, "<=": operator.le, ">=": operator.ge}


class SQLError(Exception):
    """A problem the user can fix; main() prints it as one line."""


def suggest(word, options):
    """Return a ' Did you mean ...?' hint when word is close to one of the options."""
    close = difflib.get_close_matches(word, list(options), n=1)
    return " Did you mean '%s'?" % close[0] if close else ""


def to_number(text):
    """Turn numeric text into an int or float."""
    return float(text) if "." in text else int(text)


# ---- Stage 1: tokenize -------------------------------------------------------------

def tokenize(text):
    """Split a query into (kind, value) tokens: kw, name, num, str or sym."""
    tokens = []
    for match in TOKEN_RE.finditer(text.strip()):
        kind = match.lastgroup
        value = match.group(kind)
        if kind == "bad":
            message = "Unclosed quote." if value == "'" else "Unexpected character '%s'." % value
            raise SQLError(message)
        if kind == "num":
            value = to_number(value)
        elif kind == "str":
            value = value[1:-1].replace("''", "'")
        elif value.upper() in KEYWORDS:
            kind, value = "kw", value.upper()
        tokens.append((kind, value))
    return tokens


# ---- Stage 2: parse ----------------------------------------------------------------

class Parser:
    """Walks a token list; each parse_* function consumes the part it understands."""

    def __init__(self, tokens):
        self.tokens = tokens
        self.pos = 0

    def peek(self):
        """Return the next token without consuming it."""
        return self.tokens[self.pos] if self.pos < len(self.tokens) else ("end", None)

    def accept(self, *words):
        """Consume and return the next keyword or symbol if it is one of words."""
        kind, value = self.peek()
        if kind in ("kw", "sym") and value in words:
            self.pos += 1
            return value
        return None

    def expect(self, word):
        """Consume word or fail, naming what was found instead."""
        if not self.accept(word):
            self.fail("Expected %s but found" % word)

    def take(self, kinds, label):
        """Consume and return the next token's value if its kind is one of kinds."""
        kind, value = self.peek()
        if kind not in kinds:
            self.fail("Expected a %s but found" % label)
        self.pos += 1
        return value

    def fail(self, message):
        """Raise an error quoting the next token, hinting at a keyword when it looks like a typo."""
        kind, value = self.peek()
        if kind == "end":
            raise SQLError(message + " the end of the query.")
        hint = suggest(value.upper(), KEYWORDS) if kind == "name" else ""
        raise SQLError("%s '%s'.%s" % (message, value, hint))


def parse(tokens):
    """Turn tokens into a statement dict; the parser never touches files."""
    parser = Parser(tokens)
    if not parser.accept("SELECT"):
        parser.fail("Unknown command")
    statement = parse_select(parser)
    parser.accept(";")
    if parser.peek()[0] != "end":
        parser.fail("Unexpected text after the statement:")
    return statement


def parse_select(parser):
    """Parse the rest of a SELECT after its keyword."""
    statement = {"type": "select", "items": None}
    if not parser.accept("*"):
        statement["items"] = parse_items(parser)
    parser.expect("FROM")
    statement["source"] = parser.take(("name", "str"), "table name or quoted file path")
    statement["where"] = parse_or(parser) if parser.accept("WHERE") else None
    return statement


def parse_items(parser):
    """Parse the comma-separated SELECT list into (expression, label) pairs."""
    items = [parse_term(parser)]
    while parser.accept(","):
        items.append(parse_term(parser))
    return [(expr, label_of(expr)) for expr in items]


def label_of(expr):
    """Pick the column heading shown for a SELECT item."""
    return str(expr[1])


def parse_or(parser):
    """Parse conditions joined by OR, which binds loosest."""
    expr = parse_and(parser)
    while parser.accept("OR"):
        expr = ("or", expr, parse_and(parser))
    return expr


def parse_and(parser):
    """Parse conditions joined by AND."""
    expr = parse_not(parser)
    while parser.accept("AND"):
        expr = ("and", expr, parse_not(parser))
    return expr


def parse_not(parser):
    """Parse an optional NOT in front of a comparison."""
    if parser.accept("NOT"):
        return ("not", parse_not(parser))
    return parse_compare(parser)


def parse_compare(parser):
    """Parse 'term op term', or a lone term."""
    left = parse_term(parser)
    op = parser.accept(*COMPARE)
    return ("op", op, left, parse_term(parser)) if op else left


def parse_term(parser):
    """Parse a literal, a column name or a condition in parentheses."""
    if parser.accept("("):
        expr = parse_or(parser)
        parser.expect(")")
        return expr
    kind, value = parser.peek()
    if kind in ("num", "str"):
        parser.pos += 1
        return ("lit", value)
    return ("col", parser.take(("name",), "column name"))


# ---- Stage 3: load tables ----------------------------------------------------------

def list_tables(folder="."):
    """Return the data files in folder that minisql can query."""
    return sorted(name for name in os.listdir(folder) if name.lower().endswith(DATA_EXTENSIONS))


def resolve_path(name):
    """Map a table name or quoted path to a file, expanding ~ and accepting either slash."""
    path = os.path.expanduser(name.replace("\\", "/"))
    if os.path.isdir(path):
        raise SQLError("'%s' is a folder, not a file." % name)
    if not os.path.splitext(path)[1]:
        path += ".csv"
    if not os.path.exists(path):
        raise SQLError("No table or file named '%s'." % name)
    return path


def load_table(name):
    """Read a data file into a table dict with typed values."""
    path = resolve_path(name)
    columns, rows = read_csv(path)
    infer_types(rows, len(columns))
    return {"name": name, "path": path, "columns": columns, "rows": rows}


def read_csv(path):
    """Read a CSV; utf-8-sig drops the invisible marker Excel writes before the first header."""
    try:
        with open(path, newline="", encoding="utf-8-sig") as handle:
            records = list(csv.reader(handle))
    except UnicodeDecodeError:
        raise SQLError("'%s' is not valid UTF-8 text." % path)
    if not records:
        raise SQLError("File '%s' is empty." % path)
    columns = clean_headers(records[0])
    rows = []
    for number, record in enumerate(records[1:], start=2):
        if not record:
            continue
        if len(record) != len(columns):
            raise SQLError("Line %d of '%s' has %d fields but the header has %d."
                           % (number, path, len(record), len(columns)))
        rows.append([cell if cell != "" else None for cell in record])
    return columns, rows


def clean_headers(headers):
    """Trim headers, name blanks col1, col2... and number duplicates, so all are reachable."""
    columns = []
    for index, header in enumerate(headers, start=1):
        name = header.strip() or "col%d" % index
        base, copy = name, 2
        while name.lower() in [column.lower() for column in columns]:
            name = "%s_%d" % (base, copy)
            copy += 1
        columns.append(name)
    return columns


def infer_types(rows, width):
    """Make a column numeric only if every non-empty value in it is a number.

    Types are decided per column, not per cell, so '007' stays text if any value is non-numeric.
    """
    for index in range(width):
        values = [row[index] for row in rows if row[index] is not None]
        if values and all(NUMBER_RE.fullmatch(value.strip()) for value in values):
            for row in rows:
                if row[index] is not None:
                    row[index] = to_number(row[index].strip())


# ---- Stage 4: execute --------------------------------------------------------------

def execute(statement):
    """Run a parsed statement and return (columns, rows, note); never prints."""
    return run_select(statement)


def run_select(statement):
    """Load the source table and project the requested columns."""
    table = load_table(statement["source"])
    columns = table["columns"]
    items = statement["items"] or [(("col", column), column) for column in columns]
    where = statement["where"]
    for expr in [where or ("lit", None)] + [expr for expr, _ in items]:
        check_columns(expr, columns)
    rows = [row for row in table["rows"] if where is None or evaluate(where, row, columns)]
    rows = [[evaluate(expr, row, columns) for expr, _ in items] for row in rows]
    return [label for _, label in items], rows, "from %s" % table["name"]


def check_columns(expr, columns):
    """Resolve every column name up front, so typos fail even when no rows are read."""
    if expr[0] == "col":
        resolve_column(expr[1], columns)
    for part in expr[1:]:
        if isinstance(part, tuple):
            check_columns(part, columns)


def resolve_column(name, columns):
    """Find a column's index, ignoring case."""
    lowered = [column.lower() for column in columns]
    if name.lower() in lowered:
        return lowered.index(name.lower())
    raise SQLError("Unknown column '%s'." % name)


def evaluate(expr, row, columns):
    """Compute an expression tree against one row."""
    kind = expr[0]
    if kind == "lit":
        return expr[1]
    if kind == "col":
        return row[resolve_column(expr[1], columns)]
    if kind == "not":
        return not evaluate(expr[1], row, columns)
    if kind == "and":
        return evaluate(expr[1], row, columns) and evaluate(expr[2], row, columns)
    if kind == "or":
        return evaluate(expr[1], row, columns) or evaluate(expr[2], row, columns)
    return compare(expr[1], evaluate(expr[2], row, columns), evaluate(expr[3], row, columns))


def compare(op, left, right):
    """Compare two values: NULL never matches, and text is never silently compared to numbers."""
    if left is None or right is None:
        return False
    if isinstance(left, str) != isinstance(right, str):
        raise SQLError("Cannot compare text with a number (%r and %r)." % (left, right))
    return COMPARE[op](left, right)


# ---- Stage 5: render ---------------------------------------------------------------

def render(columns, rows, note="", full=False):
    """Format results as an aligned text table with a row-count footer."""
    cells = [[format_cell(value, full) for value in row] for row in rows]
    widths = [max([len(name)] + [len(row[i]) for row in cells])
              for i, name in enumerate(columns)]
    lines = [" | ".join(name.ljust(width) for name, width in zip(columns, widths)).rstrip()]
    lines.append("-+-".join("-" * width for width in widths))
    for values, texts in zip(rows, cells):
        padded = [text.rjust(width) if isinstance(value, (int, float)) else text.ljust(width)
                  for value, text, width in zip(values, texts, widths)]
        lines.append(" | ".join(padded).rstrip())
    footer = "%d row%s" % (len(rows), "" if len(rows) == 1 else "s")
    lines.append("(%s)" % " ".join(part for part in (footer, note) if part))
    return "\n".join(lines)


def format_cell(value, full=False):
    """Show NULL as blank, whole numbers without .0, floats without noise, long text cut short."""
    if value is None:
        return ""
    if isinstance(value, float):
        return "%.12g" % value  # 12 significant digits hides float noise and a trailing .0
    text = " ".join(str(value).split())
    if len(text) > 40 and not full:
        text = text[:37] + "..."
    return text


# ---- Stage 6: main -----------------------------------------------------------------

def run_line(text, full=False):
    """Run one input line, a dot command or SQL, and return the text to print."""
    text = text.strip()
    if text.startswith("."):
        return run_command(text)
    columns, rows, note = execute(parse(tokenize(text)))
    return render(columns, rows, note, full)


def run_command(text):
    """Handle .tables and .help; .quit is handled by the prompt loop."""
    parts = text.split(None, 1)
    if parts[0] == ".help":
        return __doc__.strip()
    if parts[0] == ".tables":
        folder = os.path.expanduser(parts[1]) if len(parts) > 1 else "."
        return "\n".join(list_tables(folder)) or "No data files in '%s'." % folder
    hint = suggest(parts[0], [".tables", ".help", ".quit"])
    raise SQLError("Unknown command '%s'.%s" % (parts[0], hint))


def safe_run(text, full=False):
    """Run a line and turn every failure into one plain-English line; returns (text, ok)."""
    try:
        return run_line(text, full), True
    except SQLError as error:
        return "Error: %s" % error, False
    except OSError as error:
        reason = error.strerror or error
        return "Error: cannot read '%s': %s." % (error.filename or "file", reason), False
    except Exception as error:  # Last-resort guard: a traceback must never reach the user.
        return "Error: unexpected problem (%s: %s)." % (type(error).__name__, error), False


def main(argv):
    """Run one-shot mode when a query is given, otherwise the interactive prompt."""
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")  # Some Windows consoles cannot print every letter.
    full = "--full" in argv
    args = [arg for arg in argv if arg != "--full"]
    if args:
        output, ok = safe_run(" ".join(args), full)
        print(output)
        return 0 if ok else 1
    print("minisql: type .help for help, .quit to exit")
    try:
        while True:
            line = input("minisql> ").strip()
            if line == ".quit":
                return 0
            if line:
                print(safe_run(line, full)[0])
    except (EOFError, KeyboardInterrupt):
        print()
        return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
