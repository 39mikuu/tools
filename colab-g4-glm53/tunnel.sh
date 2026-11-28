#!/usr/bin/env bash
# Cloudflare reconnects automatically; no local forwarding process.
set -euo pipefail
exec python3 "$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)/controller.py" status "$@"
