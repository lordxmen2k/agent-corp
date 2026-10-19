"""Verify the Deny click persisted to DB."""
import sqlite3

con = sqlite3.connect('/data/control-plane.sqlite')
cur = con.cursor()
cur.execute("PRAGMA table_info(approval_request)")
print("columns:")
for c in cur.fetchall():
    print(" ", c)
print("---")
cur.execute("SELECT id, status FROM approval_request WHERE id LIKE 'test-approval-deny%'")
for row in cur.fetchall():
    print("found:", row)
cur.execute("SELECT id, status FROM approval_request ORDER BY created_at DESC LIMIT 5")
print("recent:")
for row in cur.fetchall():
    print(" ", row)
