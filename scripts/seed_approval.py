"""Seed a pending approval request for the Deny/Approve UI test."""
import sqlite3
import time

CON = sqlite3.connect('/data/control-plane.sqlite')
CUR = CON.cursor()
aid = 'test-approval-deny-' + str(int(time.time()))
CUR.execute(
    'INSERT INTO approval_request (id, thread_id, bot_id, action, summary, payload, risk, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)',
    (aid, '2919c4db3a80', '3c53a415f533', 'send_email',
     'Send launch announcement to customers@list.com (Deny test)',
     '{"to": "customers@list.com", "subject": "Cogito 3.0"}',
     'high', 'pending', time.time())
)
CON.commit()
print('inserted:', aid)
