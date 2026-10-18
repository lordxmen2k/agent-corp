"""Service presets — friendly, opinionated starting points for the Connections page.

Each preset tells the dashboard: "here's a service people commonly connect,
here's how to describe it to a non-technical user, here's the install command,
here are the env vars you need." The actual MCP server is still whatever
the user (or the preset's maintainer) provides; we just package a clear
install recipe so non-technical users don't have to read raw JSON.

Conventions:
  command  — executable to spawn (must be on PATH in the control-plane container)
  args     — list of args passed to the command
  env      — list of {key, label, help} describing required environment vars.
             The user fills these in the dashboard; we encrypt them at rest.
  install_hint — short user-facing sentence describing what to do
  docs_url — where the user can get more info / the actual credentials
"""
from __future__ import annotations

from typing import Any

# ---------------------------------------------------------------------------
# Presets
# ---------------------------------------------------------------------------

PRESETS: list[dict[str, Any]] = [
    {
        "id": "preset.notion",
        "name": "Notion",
        "icon": "📝",
        "category": "productivity",
        "summary": "Read and write pages in your Notion workspace.",
        "install_hint": "Connect a Notion integration token. We use the official mcp-server-notion.",
        "docs_url": "https://github.com/makenotion/notion-mcp-server",
        "command": "npx",
        "args": ["-y", "@notionhq/notion-mcp-server"],
        "env": [
            {"key": "NOTION_TOKEN", "label": "Notion integration token", "help": "Create one at notion.so/my-integrations. Share the pages you want accessible with the integration."},
        ],
        "tags": ["docs", "wiki", "writing"],
    },
    {
        "id": "preset.github",
        "name": "GitHub",
        "icon": "🐙",
        "category": "dev",
        "summary": "Read repos, issues, PRs, and gists through the GitHub MCP server.",
        "install_hint": "Provide a GitHub personal access token (fine-grained, repo scope).",
        "docs_url": "https://github.com/modelcontextprotocol/servers",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-github"],
        "env": [
            {"key": "GITHUB_PERSONAL_ACCESS_TOKEN", "label": "GitHub PAT", "help": "Generate at github.com/settings/tokens. Use fine-grained with repo + read:user scopes."},
        ],
        "tags": ["code", "git", "issues"],
    },
    {
        "id": "preset.slack",
        "name": "Slack",
        "icon": "💬",
        "category": "communication",
        "summary": "Read and post messages in Slack channels.",
        "install_hint": "Create a Slack app with channels:read, channels:history, chat:write scopes.",
        "docs_url": "https://github.com/modelcontextprotocol/servers",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-slack"],
        "env": [
            {"key": "SLACK_BOT_TOKEN", "label": "Slack bot token", "help": "Bot User OAuth Token (xoxb-...) from api.slack.com/apps."},
            {"key": "SLACK_TEAM_ID", "label": "Slack team ID", "help": "T... ID from your Slack URL."},
        ],
        "tags": ["chat", "team"],
    },
    {
        "id": "preset.google_calendar",
        "name": "Google Calendar",
        "icon": "📅",
        "category": "productivity",
        "summary": "View and create events on your Google Calendar.",
        "install_hint": "Set up OAuth — see the Google Calendar MCP setup guide.",
        "docs_url": "https://github.com/modelcontextprotocol/servers",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-gcal"],
        "env": [
            {"key": "GCAL_OAUTH_CLIENT_ID", "label": "OAuth client ID", "help": "From console.cloud.google.com."},
            {"key": "GCAL_OAUTH_CLIENT_SECRET", "label": "OAuth client secret", "help": "From console.cloud.google.com."},
        ],
        "tags": ["calendar", "schedule"],
    },
    {
        "id": "preset.linear",
        "name": "Linear",
        "icon": "📐",
        "category": "dev",
        "summary": "Create and update Linear issues.",
        "install_hint": "Generate an API key at linear.app/settings/api.",
        "docs_url": "https://linear.app/docs/api-reference",
        "command": "npx",
        "args": ["-y", "linear-mcp-server"],
        "env": [
            {"key": "LINEAR_API_KEY", "label": "Linear API key", "help": "Personal API key from Linear settings."},
        ],
        "tags": ["issues", "pm"],
    },
    {
        "id": "preset.filesystem",
        "name": "Filesystem (local)",
        "icon": "🗂",
        "category": "dev",
        "summary": "Read and list files in a folder of your choice.",
        "install_hint": "Point it at any directory the control plane can see.",
        "docs_url": "https://github.com/modelcontextprotocol/servers",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-filesystem", "/data/workspaces"],
        "env": [],
        "tags": ["files", "local"],
    },
    {
        "id": "preset.fetch",
        "name": "Fetch (HTTP)",
        "icon": "🌐",
        "category": "lookup",
        "summary": "Fetch a URL and return its text content.",
        "install_hint": "No credentials needed.",
        "docs_url": "https://github.com/modelcontextprotocol/servers",
        "command": "uvx",
        "args": ["mcp-server-fetch"],
        "env": [],
        "tags": ["web", "http"],
    },
    {
        "id": "preset.postgres",
        "name": "PostgreSQL",
        "icon": "🐘",
        "category": "data",
        "summary": "Read-only SQL queries against a Postgres database.",
        "install_hint": "Provide a read-only DB connection string.",
        "docs_url": "https://github.com/modelcontextprotocol/servers",
        "command": "npx",
        "args": ["-y", "@modelcontextprotocol/server-postgres"],
        "env": [
            {"key": "POSTGRES_URL", "label": "Postgres URL", "help": "postgresql://readonly_user:pass@host:5432/db"},
        ],
        "tags": ["sql", "db"],
    },
]


def list_presets() -> list[dict[str, Any]]:
    return PRESETS


def get_preset(preset_id: str) -> dict[str, Any] | None:
    for p in PRESETS:
        if p["id"] == preset_id:
            return p
    return None