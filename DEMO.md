# 60-second demo

Run everything from `samples/`. Five queries, one story: "I have some files and a question, and no time to open Excel."

1. **Any file is a table** (10 s)
   `python ../minisql.py "SELECT * FROM students ORDER BY marks DESC LIMIT 5"`
   No import or server is needed. The CSV is the database.

2. **Summaries in one line** (10 s)
   `python ../minisql.py "SELECT city, COUNT(*) AS students, AVG(marks) AS average FROM students GROUP BY city ORDER BY average DESC"`

3. **Messy real-world exports just work** (10 s)
   `python ../minisql.py "SELECT country, COUNT(*) AS orders, SUM(amount) AS total FROM orders_eu GROUP BY country ORDER BY total DESC"`
   This file is an old latin-1 export with names like Søren Ødegaard. It opens without an error.

4. **Mistakes get help, not a traceback** (10 s)
   `python ../minisql.py "SELECT nmae FROM students"`
   The output is `Error: Unknown column 'nmae'. Did you mean 'name'?`

5. **The question nobody answers this fast with a spreadsheet** (20 s)
   `python ../minisql.py "SELECT path, COUNT(*) AS errors FROM 'access.log' WHERE status >= 500 GROUP BY path ORDER BY errors DESC"`
   This queries a raw web server log directly. `/checkout` is failing far more than any other page. Malformed lines are skipped and counted, never fatal. All of this comes from one Python file with nothing installed.
