"""Check company state in the DB."""
import sqlite3
con = sqlite3.connect('/data/control-plane.sqlite')
cur = con.cursor()
cur.execute("SELECT id, name, status, container_port, base_url, container_id, volume_path FROM company")
print("=== companies ===")
for r in cur.fetchall():
    print(' ', r)
print("\n=== company_model ===")
cur.execute("SELECT * FROM company_model")
for r in cur.fetchall():
    print(' ', r)