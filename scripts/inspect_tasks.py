"""Inspect tasks.json structure."""
import json

with open('/data/companies/companies/a24f0f554f2a/tasks.json') as f:
    data = json.load(f)

tasks = data.get('tasks', [])
print('tasks count:', len(tasks))
for t in tasks[-12:]:
    if isinstance(t, dict):
        tid = t.get('id', '?')[:8]
        state = t.get('state', '?')
        title = str(t.get('title',''))[:60]
        assigned = t.get('assigned_to', '')
        print(f'  {tid} | state={state} | assigned={assigned} | title={title}')