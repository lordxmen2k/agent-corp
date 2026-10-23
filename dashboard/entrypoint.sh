#!/bin/sh
#
# THE DASHBOARD'S ENTRYPOINT.
#
# The control plane's API is behind a key when one is configured, and
# the ONE secrets file (config/secrets.env on the host, mounted here
# read-only at /etc/agent-corp/secrets.env) is where that key lives.
#
# So the dashboard's OWN SERVER sends the key: this script reads it out
# of the file when the container starts, renders the nginx config with
# it, and hands that config to nginx. Every /api call the browser makes
# then carries the key, so the browser never has to be given it -- no
# pasting, no re-pasting, and no 401 banner because a tab lost it.
#
# The FILE is the source of truth. The key that comes out of it wins
# over anything a browser sends, because nginx SETS the X-API-Key
# header instead of appending to it: a stale key left in a tab cannot
# break the dashboard.
#
# Usage:
#   entrypoint.sh                 render the config, then run the CMD
#   entrypoint.sh --render-only   render the config and stop
#
# The rules for reading the file are the control plane's own (see
# agentkernel/secrets_loader.py): the name must match exactly, the
# value may be quoted, and the file may be CRLF or carry a UTF-8 BOM.
# A MISSING file is not an error -- it means the control plane's API is
# in its open mode, which works.
#
set -eu

# Where the secrets file is mounted (the same path the control plane
# uses), where the template lives, and where the rendered config goes.
SECRETS_FILE="${AGENT_CORP_SECRETS_FILE:-/etc/agent-corp/secrets.env}"
TEMPLATE="${AGENT_CORP_NGINX_TEMPLATE:-/etc/nginx/nginx.conf.template}"
OUTPUT="${AGENT_CORP_NGINX_OUTPUT:-/etc/nginx/conf.d/default.conf}"

# Read AGENT_CORP_API_KEY out of a KEY=VALUE secrets file.
#
# The rules are the control plane's own, so the two never disagree
# about which key the deployment is running with:
#
#   * the name must match EXACTLY, so X_AGENT_CORP_API_KEY= and a
#     commented-out line are not mistaken for it;
#   * the value may be quoted;
#   * a CRLF file is fine: the CR goes with the whitespace;
#   * the FIRST non-empty value wins, the way the control plane's own
#     loader takes it.
read_api_key() {
    _file="$1"
    [ -f "$_file" ] || return 0
    tr -d '\r' < "$_file" \
        | sed -n 's/^[[:space:]]*AGENT_CORP_API_KEY[[:space:]]*=//p' \
        | sed -e 's/^[[:space:]]*//' \
              -e 's/[[:space:]]*$//' \
              -e 's/^"\(.*\)"$/\1/' \
              -e "s/^'\\(.*\\)'\$/\\1/" \
        | grep -v '^$' \
        | head -n 1
}

KEY="$(read_api_key "$SECRETS_FILE")"

# A key holding a quote or a control character would break the config
# it is rendered into, so it is refused rather than rendered.
if printf '%s' "$KEY" | grep -q '["[:cntrl:]]'; then
    echo "dashboard: AGENT_CORP_API_KEY in $SECRETS_FILE holds a quote or a control character -- ignoring it" >&2
    KEY=""
fi

# Escape the key for the sed replacement: an unescaped & (or the
# delimiter) would rewrite the config instead of filling it in.
ESCAPED_KEY="$(printf '%s' "$KEY" | sed -e 's/[\\&|]/\\&/g')"

# Render the config.
#
# ONLY the placeholder is replaced. nginx's own variables ($host,
# $remote_addr, $control_plane, $http_upgrade, ...) are left alone: a
# blanket envsubst over the config would eat them and the dashboard
# would stop working.
sed "s|@@AGENT_CORP_API_KEY@@|$ESCAPED_KEY|g" "$TEMPLATE" | tr -d '\r' > "$OUTPUT"

# Say what happened, never the key itself.
if [ -n "$KEY" ]; then
    echo "dashboard: the control plane's API key came from $SECRETS_FILE" >&2
else
    echo "dashboard: no AGENT_CORP_API_KEY in $SECRETS_FILE -- the control plane's API is open" >&2
fi

if [ "${1:-}" = "--render-only" ]; then
    exit 0
fi

if [ "$#" -eq 0 ]; then
    set -- nginx -g 'daemon off;'
fi

exec "$@"
