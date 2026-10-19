#!/usr/bin/env python3
"""Test the threads endpoint with various brief inputs."""
import json
import sys
import urllib.request
import urllib.error

def post(path, body):
    url = f"http://localhost:8080{path}"
    data = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        url, data=data, method="POST",
        headers={"Content-Type": "application/json"},
    )
    try:
        return urllib.request.urlopen(req).getcode(), urllib.request.urlopen(req).read().decode()
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode()

tests = [
    ("empty brief with title", {"title": "ok", "brief": ""}),
    ("null brief with title", {"title": "ok", "brief": None}),
    ("no brief key with title", {"title": "ok"}),
    ("very long brief", {"title": "long", "brief": "x" * 50000}),
    ("normal brief", {"title": "test", "brief": "Test brief from error-path test"}),
    ("empty title", {"brief": "ok", "title": ""}),
    ("null title", {"brief": "ok", "title": None}),
    ("whitespace title", {"title": "   ", "brief": "x"}),
]

for name, body in tests:
    code, text = post("/api/v2/threads", body)
    if code == 200:
        d = json.loads(text)
        print(f"[{code}] {name}: thread_id={d.get('id','?')} state={d.get('state','?')}")
    else:
        print(f"[{code}] {name}: {text[:120]}")
