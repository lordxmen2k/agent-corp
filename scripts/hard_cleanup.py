"""Hard-delete all test threads and routines for a true clean state. Lists tables first."""
import sqlite3

con = sqlite3.connect('/data/control-plane.sqlite')
cur = con.cursor()

# 1. List all tables
cur.execute("SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' AND name NOT LIKE 'alembic_%'")
TABLES = [r[0] for r in cur.fetchall()]
print("tables:", TABLES)

print("\n=== HARD CLEANUP ===")
for table in ('thread', 'routine', 'approval_request'):
    if table not in TABLES:
        continue
    cur.execute(f"SELECT COUNT(*) FROM {table}")
    before = cur.fetchone()[0]
    cur.execute(f"DELETE FROM {table}")
    print(f"  {table}: deleted {cur.rowcount} (was {before})")

con.commit()

# Verify
print("\n=== AFTER CLEANUP ===")
for table in TABLES:
    cur.execute(f"SELECT COUNT(*) FROM {table}")
    print(f"  {table}: {cur.fetchone()[0]}")

# Things we kept
cur.execute("SELECT COUNT(*) FROM bot WHERE status != 'deleted'")
print(f"\nactive bots: {cur.fetchone()[0]}")
cur.execute("SELECT COUNT(*) FROM skill")
print(f"skills: {cur.fetchone()[0]}")
cur.execute("SELECT COUNT(*) FROM plugin")
print(f"plugins: {cur.fetchone()[0]}")