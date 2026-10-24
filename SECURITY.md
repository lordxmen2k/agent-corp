# Security

What agent-corp protects, what it does not, and how to tell us when
something is wrong.

## Reporting a vulnerability

**Do not open a public issue.**

Email **lordxmen2k@gmail.com** with:

- what you found, in enough detail that it can be reproduced;
- what an attacker gets;
- the version or commit you tested (the commit subject carries the
  version);
- whether anybody else already knows.

We will acknowledge it, and we will tell you when it is fixed. If you
found something that puts a stored provider key at risk, say so in the
subject line: that is the one class of problem we treat as urgent.

Tico Internet LLC is the copyright holder for this project; the address
above reaches the maintainer.

## What is protected

**The control plane's API key.** When one is configured, every `/api`
request must carry it. The dashboard holds the key -- it reads it out
of the ONE secrets file (`config/secrets.env`, mounted read-only) and
sends it with every call -- so the browser never has it. The key in a
tab cannot be stale enough to break the dashboard, and a key typed
into the browser cannot make the dashboard talk to the wrong control
plane.

**Provider API keys at rest.** The keys you enter for MiniMax,
Anthropic, OpenAI and Google are encrypted with Fernet before they are
written to the control plane's database. The key that encrypts them is
`master.key`, in the control plane's data directory, with mode `0600`.

**The control plane itself is not published.** It is reachable only
from the dashboard's network. The dashboard is the only thing with a
host port, and it is bound to the loopback by default.

## What is NOT protected -- read this before you expose it

**The API is OPEN when no key is configured.** This is deliberate: the
product has to run on a laptop with nothing configured, and a security
control that has to be switched on before it works is a control nobody
switches on. It is also the single most important thing to know before
you publish this stack to a network.

So, if you change the bind address:

```bash
BIND_ADDR=0.0.0.0 docker compose up -d
```

then you MUST, in this order:

1. set `AGENT_CORP_API_KEY` in `config/secrets.env` (the dashboard
   picks it up on its next start), and
2. put a certificate in `config/tls` so the dashboard serves HTTPS,
   and
3. know that anything that can reach the port can use the API.

`BIND_ADDR` defaults to `127.0.0.1` for exactly this reason. Changing
it is a decision somebody makes out loud.

**TLS is optional.** With no certificate the dashboard serves plain
HTTP, because that is the laptop case and it has to keep working. On a
network that is not yours, put a certificate in `config/tls` (see
[`docs/runbook.md`](docs/runbook.md)) before you expose the port.

**`master.key` is the crown jewel.** It decrypts every stored provider
key. If it is lost, every encrypted provider key in the database
becomes permanently undecryptable and the operator has to re-enter all
of them. If it leaks, every provider key leaks with it. Back it up
(`scripts/backup_volume.py` puts it in the archive), keep it out of the
repository, and do not paste it anywhere.

**The dashboard's container sees the secrets file.** It is mounted
read-only and the dashboard reads exactly one thing out of it (the API
key). The file is the source of truth for every provider key too, so
the file's permissions matter: keep it readable by the operator only.

## What we do not do

- We do not ship a default password, a default API key or a default
  certificate. The operator supplies all three.
- We do not log the API key, the provider keys or `master.key`. The
  dashboard says where the key came from, never what it is.
- We do not send anything about a job to a provider except the work
  itself.

## Supported versions

The hardening line (v2.2.x) is the supported line. Fixes are made
against the newest commit; older releases are not patched.
