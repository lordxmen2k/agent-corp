import sqlite3, json, time, sys
con = sqlite3.connect('/data/control-plane.sqlite')
cur = con.cursor()
cur.execute("SELECT name FROM sqlite_master WHERE type='table'")
tables = [r[0] for r in cur.fetchall()]
print('tables:', tables)
if 'approval_request' not in tables:
    print('NO approval_request table; available:', tables)
    sys.exit(0)
aid = 'test-approval-' + str(int(time.time()))
payload = json.dumps({'to': 'customers@list.com', 'subject': 'Cogito 3.0'})
cur.execute(
    'INSERT INTO approval_request (id, thread_id, bot_id, action, summary, payload, risk, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
    (aid, '88eff9eb654d', '7cad992b1594', 'send_email', 'Send launch announcement to customers@list.com', payload, 'high', 'pending', time.time())
)
con.commit()
print('inserted:', aid)
