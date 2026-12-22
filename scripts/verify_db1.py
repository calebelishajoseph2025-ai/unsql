import sqlite3
from pathlib import Path

conn = sqlite3.connect("scratch/sqlite/db1.sqlite")
c = conn.cursor()
c.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = [r[0] for r in c.fetchall()]
print("Tables in db1.sqlite:", tables)
for t in tables:
    cnt = c.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
    print(f"  Table {t}: {cnt} rows")
conn.close()
