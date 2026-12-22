#!/bin/sh
# The container's start command.
#
# 1. The release step: `alembic upgrade head`. Idempotent: on a database already at head it
#    changes nothing, so every start and restart runs it. A failed migration stops here, and
#    the old schema is never served by new code.
# 2. uvicorn on $PORT (default 8000). With TRUSTED_PROXY_HOPS >= 1 it trusts
#    X-Forwarded-For and X-Forwarded-Proto only from FORWARDED_ALLOW_IPS (comma-separated
#    addresses or networks, default 127.0.0.1); "*" is refused, since it would let any
#    client choose its own address and scheme. With no trusted hops it ignores them.
set -eu

port="${PORT:-8000}"
hops="${TRUSTED_PROXY_HOPS:-0}"
allow="${FORWARDED_ALLOW_IPS:-127.0.0.1}"

case "$hops" in
  '' | *[!0-9]*)
    echo "TRUSTED_PROXY_HOPS must be a whole number" >&2
    exit 64
    ;;
esac
case "$allow" in
  *'*'*)
    echo "FORWARDED_ALLOW_IPS must name the proxy's addresses; '*' is refused" >&2
    exit 64
    ;;
esac

alembic upgrade head

set -- uvicorn --factory twiggy.api.app:create_app --host 0.0.0.0 --port "$port"
if [ "$hops" -ge 1 ]; then
  set -- "$@" --proxy-headers --forwarded-allow-ips "$allow"
else
  set -- "$@" --no-proxy-headers
fi
exec "$@"
