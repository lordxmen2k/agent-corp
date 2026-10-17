# Agent Corp Makefile
# All commands work from the repo root. On Windows MINGW64 they
# work too — but you need `make` installed (Git for Windows does
# NOT ship it; see the "Installing make" section below).
#
# If you don't have make, the "Manual equivalent" code blocks in
# the README (and below in this file) work as plain bash. The
# Makefile is just a thin wrapper.
#
# The user has GIT_SSL_NO_VERIFY=1 set in their shell — same here.

SHELL := /bin/bash
export GIT_SSL_NO_VERIFY := 1

# Compose command (v1 syntax; works on all Docker installs)
DOCKER_COMPOSE := GIT_SSL_NO_VERIFY=1 docker compose

# Python interpreter. On MINGW64 it's `python`; on Linux/Mac it's
# `python3`. Default to python3 (the common case) and let the user
# override with `make PYTHON=python ...` if their system lacks it.
PYTHON ?= python3
export PYTHON

# Where the API keys live. Copy .env.example to .env and fill in.
ENV_FILE := .env
-include $(ENV_FILE)
export

# ---- installing make (Windows) ----
# If `make` is missing, run one of these once:
#   choco install make                       (if you have Chocolatey)
#   scoop install make                       (if you have Scoop)
#   winget install GnuWin32.Make            (if you have winget)
# Or download a single binary from ezwinports / GnuWin and put
# make.exe on PATH (e.g. C:\Program Files\Git\mingw64\bin\).
# On Linux/Mac: `apt install make` / `brew install make` (usually
# already installed).

# ---- help ----

.PHONY: help
help:
	@echo "Agent Corp make targets:"
	@echo "  make build        Build all docker images (control-plane, dashboard, company-image)"
	@echo "  make up           Start control-plane + dashboard in detached mode"
	@echo "  make down         Stop and remove containers (keeps volumes)"
	@echo "  make down-v       Stop and remove containers + volumes (wipes DB)"
	@echo "  make restart      down + up"
	@echo "  make logs         Tail control-plane logs"
	@echo "  make logs-all     Tail logs for all services"
	@echo "  make status       Show running containers + ports"
	@echo "  make verify       Hit /api/health and /api/companies to confirm the stack is up"
	@echo "  make v084-test    Confirm a spawned company has MINIMAX_API_KEY in its env"
	@echo "  make v084-proxy-test  End-to-end: create company, hit proxy, cleanup"
	@echo "  make test         Run the offline unit tests (skips without fastapi)"
	@echo "  make test-live    Run the e2e control plane boot test (requires fastapi)"
	@echo "  make release TAG=v0.X.Y    Tag + push + publish GitHub release with source zip"
	@echo "  make clean        Remove build artifacts and orphaned images"
	@echo ""
	@echo "If 'make' is missing, see the 'Installing make' section at the"
	@echo "top of this Makefile. The README has the manual bash equivalents."

# ---- docker stack ----

.PHONY: build
build:
	$(DOCKER_COMPOSE) build --no-cache control-plane dashboard company-image

.PHONY: up
up: build
	$(DOCKER_COMPOSE) up -d control-plane dashboard
	@echo ""
	@echo "Stack is starting. Wait ~5s then 'make verify'."
	@echo "(If you see 'no such column: company.base_url', the image"
	@echo " wasn't rebuilt — re-run 'make up'.)"

.PHONY: down
down:
	$(DOCKER_COMPOSE) down

.PHONY: down-v
down-v:
	$(DOCKER_COMPOSE) down -v

.PHONY: restart
restart: down
	$(MAKE) up
	@echo "Stack restarted. Wait ~5s then 'make verify'."

.PHONY: logs
logs:
	$(DOCKER_COMPOSE) logs -f control-plane

.PHONY: logs-all
logs-all:
	$(DOCKER_COMPOSE) logs -f

.PHONY: status
status:
	@$(DOCKER_COMPOSE) ps
	@echo "---"
	@echo "Control plane env (verify API keys are present):"
	@$(DOCKER_COMPOSE) exec -T control-plane env 2>/dev/null | grep -E "API_KEY|AGENT_CORP_" || echo "  (control plane not running)"

# ---- verify ----
# These are the post-up sanity checks. If any of these fail, the
# stack is broken in the way the v0.8.1/v0.8.2 bugs broke it.

.PHONY: verify
verify:
	@echo "1. /api/health"
	@curl -sS http://localhost:8080/api/health || echo "  FAILED"
	@echo ""
	@echo "2. /api/companies (was 500 in v0.8.1)"
	@curl -sS http://localhost:8080/api/companies || echo "  FAILED"
	@echo ""
	@echo "3. /api/catalog/quickstart"
	@curl -sS http://localhost:8080/api/catalog/quickstart | head -c 300 || echo "  FAILED"
	@echo ""
	@echo "4. v0.8.5 migration status (look for 'added company.base_url column')"
	@$(DOCKER_COMPOSE) logs --no-color control-plane 2>/dev/null | grep -E "v0\.8\.5|base_url" | tail -3 || echo "  (no migration line found)"

# v0.8.3 verify: confirm the spawned company container has the
# API key. This catches the bug where the control plane didn't
# pass API keys through to the company container.
.PHONY: v084-test
v084-test:
	@echo "Spawned company containers:"
	@CID=$$($(DOCKER_COMPOSE) ps --filter "name=agent-corp-company-" -q | head -1); \
	if [ -z "$$CID" ]; then \
		echo "  (none — create a company in the dashboard first)"; \
		exit 1; \
	fi; \
	echo "  $$CID"; \
	echo ""; \
	echo "Env of company container (looking for *_API_KEY):"; \
	$(DOCKER) exec $$CID env 2>/dev/null | grep -E "API_KEY|COMPANY_ID|COMPANY_PORT" || echo "  (no API keys found)"

# v0.8.4 verify: confirm the HTTP proxy works for /agents, /tasks, /pings.
# Create a company first (or use an existing one).
.PHONY: v084-proxy-test
v084-proxy-test:
	@echo "Creating test company via Quick Start..."
	@RESP=$$(curl -sS -X POST http://localhost:8080/api/companies \
		-H "Content-Type: application/json" \
		-d '{"name":"makefile-v084-test","quickstart":true}'); \
	CID=$$(echo "$$RESP" | $PYTHON -c "import json,sys; print(json.loads(sys.stdin.read())['id'])"); \
	echo "  company id: $$CID"; \
	echo "  base_url:   $$(echo "$$RESP" | $PYTHON -c "import json,sys; print(json.loads(sys.stdin.read())['base_url'])")"; \
	echo ""; \
	for ep in agents tasks pings; do \
		echo "/api/companies/$$CID/$$ep:"; \
		curl -sS -o /dev/null -w "  HTTP %{http_code}\n" "http://localhost:8080/api/companies/$$CID/$$ep"; \
	done; \
	echo ""; \
	echo "Cleaning up..."; \
	curl -sS -X DELETE "http://localhost:8080/api/companies/$$CID" > /dev/null; \
	echo "  done"

# ---- tests ----

.PHONY: test
test:
	@cd control-plane && $PYTHON -m unittest discover -s tests -v 2>&1 | tail -30

.PHONY: test-live
test-live:
	@cd control-plane && $PYTHON -m unittest tests.test_control_plane_boot -v 2>&1 | tail -40

# ---- release ----
# make release TAG=v0.8.5
# Builds the source zip, pushes the tag, creates a GitHub release,
# and uploads the zip as a release asset.
#
# Requires: GITHUB_TOKEN env var with repo scope on lordxmen2k/agent-corp.

.PHONY: release
release:
	@if [ -z "$(TAG)" ]; then echo "Usage: make release TAG=v0.X.Y"; exit 1; fi
	@echo "Tagging $(TAG)..."
	git tag -a $(TAG) -m "$(TAG)"
	GIT_SSL_NO_VERIFY=1 git push origin $(TAG)
	@echo "Building source zip..."
	@rm -f agent-corp-$(TAG).source.zip
	git archive --format=zip --prefix=agent-corp- HEAD -o agent-corp-$(TAG).source.zip
	@echo "Creating GitHub release..."
	@if [ -z "$$GITHUB_TOKEN" ]; then \
		echo "  GITHUB_TOKEN not set. Run:"; \
		echo "  export GITHUB_TOKEN=<your pat>"; \
		echo "  then re-run 'make release TAG=$(TAG)' (the tag is already pushed)."; \
		exit 1; \
	fi
	@printf '## %s\n\nAuto-generated release. Full source: agent-corp-%s.source.zip\n\nSee README.md and the linked issues for changelog.\n' "$(TAG)" "$(TAG)" > /tmp/release_body_$$$$.md
	@RELEASE_JSON=$$(curl -sS -X POST \
		-H "Authorization: token $$GITHUB_TOKEN" \
		-H "Accept: application/vnd.github+json" \
		-d "$$($PYTHON -c "import json,sys; print(json.dumps({'tag_name':'$(TAG)','name':'$(TAG)','draft':False,'prerelease':False,'target_commitish':'main'}))")" \
		https://api.github.com/repos/lordxmen2k/agent-corp/releases"); \
	RELEASE_ID=$$(echo "$$RELEASE_JSON" | $PYTHON -c "import json,sys; print(json.loads(sys.stdin.read())['id'])" 2>/dev/null || echo ""); \
	if [ -z "$$RELEASE_ID" ]; then \
		echo "  Release create failed:"; echo "$$RELEASE_JSON"; \
		echo "  Maybe the tag already has a release. Reusing existing upload URL."; \
		UPLOAD_URL=$$(curl -sS -H "Authorization: token $$GITHUB_TOKEN" \
			https://api.github.com/repos/lordxmen2k/agent-corp/releases/tags/$(TAG) | $PYTHON -c "import json,sys; print(json.loads(sys.stdin.read())['upload_url'].replace('{?name,label}',''))"); \
	else \
		echo "  release id: $$RELEASE_ID"; \
		UPLOAD_URL="https://uploads.github.com/repos/lordxmen2k/agent-corp/releases/$$RELEASE_ID/assets"; \
		curl -sS -X PATCH \
			-H "Authorization: token $$GITHUB_TOKEN" \
			-H "Content-Type: application/json" \
			-d "$$($PYTHON -c "import json; print(json.dumps({'body':open('/tmp/release_body_$$$$.md').read()}))")" \
			https://api.github.com/repos/lordxmen2k/agent-corp/releases/$$RELEASE_ID > /dev/null; \
	fi
	@echo "Uploading source zip..."
	curl -sS -X POST \
		-H "Authorization: token $$GITHUB_TOKEN" \
		-H "Content-Type: application/zip" \
		--data-binary "@agent-corp-$(TAG).source.zip" \
		"$$UPLOAD_URL?name=agent-corp-$(TAG).source.zip" | $PYTHON -c "import json,sys; r=json.loads(sys.stdin.read()); print('  uploaded:', r.get('name','?'), '(', r.get('size','?'), 'bytes )')"
	@rm -f /tmp/release_body_$$$$.md
	@echo "Done. https://github.com/lordxmen2k/agent-corp/releases/tag/$(TAG)"

# ---- cleanup ----

.PHONY: clean
clean:
	@echo "Removing local source zips..."
	rm -f agent-corp-*-source.zip
	@echo "Pruning dangling docker images..."
	$(DOCKER_COMPOSE) down --remove-orphans || true
	docker image prune -f || true
