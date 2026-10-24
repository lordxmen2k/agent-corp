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
# TLS IS OPTIONAL.
#
# The operator may drop a certificate and a key into the TLS directory
# (./config/tls on the host, mounted read-only at /etc/agent-corp/tls).
# When they are there, the HTTPS server block is rendered, the plain
# HTTP server block redirects to HTTPS, and the API key is injected on
# BOTH.
#
# When they are not there, the HTTPS block is removed from the config
# and the dashboard serves plain HTTP exactly as it did before. That is
# not a fallback that was planned for -- it is the laptop case, and it
# has to keep working. nginx REFUSES TO START when ssl_certificate
# points at a file that is not there, so the block cannot simply be
# left in the config: it has to be taken out.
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

# Where the operator's certificate and key are, and the port the
# dashboard's HTTPS is PUBLISHED on (the container always listens on
# 443; the host port is the operator's choice, and the HTTP redirect
# has to send the browser to the port that is actually there).
TLS_DIR="${AGENT_CORP_TLS_DIR:-/etc/agent-corp/tls}"
PUBLIC_HTTPS_PORT="${AGENT_CORP_PUBLIC_HTTPS_PORT:-443}"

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

# Escape a value for a sed replacement: an unescaped & (or the
# delimiter) would rewrite the config instead of filling it in.
sed_escape() {
    printf '%s' "$1" | sed -e 's/[\\&|]/\\&/g'
}

KEY="$(read_api_key "$SECRETS_FILE")"

# A key holding a quote or a control character would break the config
# it is rendered into, so it is refused rather than rendered.
if printf '%s' "$KEY" | grep -q '["[:cntrl:]]'; then
    echo "dashboard: AGENT_CORP_API_KEY in $SECRETS_FILE holds a quote or a control character -- ignoring it" >&2
    KEY=""
fi

ESCAPED_KEY="$(sed_escape "$KEY")"

# ---- TLS ------------------------------------------------------------------
#
# The certificate and the key are the OPERATOR'S. The dashboard never
# invents one and never ships one: it wires the path and serves what
# the operator put there.
#
# Three name pairs are accepted, in this order, so an operator does not
# have to rename the files a certificate authority gave them:
#
#   server.crt     + server.key
#   fullchain.pem  + privkey.pem
#   cert.pem       + key.pem
#
# A certificate with NO key is a half-configured deployment: nginx
# would refuse to start, so the HTTPS block is left out and the
# dashboard serves plain HTTP -- and says so.
TLS_CERT=""
TLS_KEY=""
find_tls_pair() {
    for _pair in "server.crt server.key" \
                 "fullchain.pem privkey.pem" \
                 "cert.pem key.pem"; do
        set -- $_pair
        if [ -f "$TLS_DIR/$1" ] && [ -f "$TLS_DIR/$2" ]; then
            TLS_CERT="$TLS_DIR/$1"
            TLS_KEY="$TLS_DIR/$2"
            return 0
        fi
    done
    return 1
}

if find_tls_pair; then
    TLS_ON=1
else
    TLS_ON=0
    if [ -d "$TLS_DIR" ] && [ -n "$(ls -A "$TLS_DIR" 2>/dev/null || true)" ]; then
        echo "dashboard: $TLS_DIR holds files but no certificate AND key pair -- serving plain HTTP" >&2
    fi
fi

# ---- render ---------------------------------------------------------------
#
# Two steps, in this order:
#
#   1. take out the server blocks that do not belong. With a
#      certificate, the plain HTTP block goes and the redirect block
#      comes in; without one, the redirect block and the HTTPS block go.
#   2. fill the placeholders in.
#
# ONLY the placeholders are replaced. nginx's own variables ($host,
# $remote_addr, $control_plane, $http_upgrade, ...) are left alone: a
# blanket envsubst over the config would eat them and the dashboard
# would stop working.
WORK="${OUTPUT}.work"

if [ "$TLS_ON" = "1" ]; then
    # Keep the redirect and the HTTPS block; drop the plain server.
    sed -e '/@@BEGIN_HTTP_PLAIN@@/,/@@END_HTTP_PLAIN@@/d' \
        "$TEMPLATE" > "$WORK"
    PORT_SUFFIX=""
    if [ -n "$PUBLIC_HTTPS_PORT" ] && [ "$PUBLIC_HTTPS_PORT" != "443" ]; then
        PORT_SUFFIX=":$PUBLIC_HTTPS_PORT"
    fi
else
    # Keep the plain server; drop the redirect and the HTTPS block.
    sed -e '/@@BEGIN_HTTP_REDIRECT@@/,/@@END_HTTP_REDIRECT@@/d' \
        -e '/@@BEGIN_TLS@@/,/@@END_TLS@@/d' \
        "$TEMPLATE" > "$WORK"
    PORT_SUFFIX=""
fi

ESCAPED_CERT="$(sed_escape "$TLS_CERT")"
ESCAPED_KEY_PATH="$(sed_escape "$TLS_KEY")"
ESCAPED_PORT="$(sed_escape "$PORT_SUFFIX")"

sed -e "s|@@AGENT_CORP_API_KEY@@|$ESCAPED_KEY|g" \
    -e "s|@@TLS_CERT@@|$ESCAPED_CERT|g" \
    -e "s|@@TLS_KEY@@|$ESCAPED_KEY_PATH|g" \
    -e "s|@@HTTPS_PORT@@|$ESCAPED_PORT|g" \
    -e '/^#[[:space:]]*@@BEGIN_[A-Z_]*@@[[:space:]]*$/d' \
    -e '/^#[[:space:]]*@@END_[A-Z_]*@@[[:space:]]*$/d' \
    "$WORK" | tr -d '\r' > "$OUTPUT"
rm -f "$WORK"

# Say what happened, never the key itself.
if [ -n "$KEY" ]; then
    echo "dashboard: the control plane's API key came from $SECRETS_FILE" >&2
else
    echo "dashboard: no AGENT_CORP_API_KEY in $SECRETS_FILE -- the control plane's API is open" >&2
fi

if [ "$TLS_ON" = "1" ]; then
    echo "dashboard: serving HTTPS with $TLS_CERT" >&2
else
    echo "dashboard: no certificate in $TLS_DIR -- serving plain HTTP" >&2
fi

if [ "${1:-}" = "--render-only" ]; then
    exit 0
fi

if [ "$#" -eq 0 ]; then
    set -- nginx -g 'daemon off;'
fi

exec "$@"
