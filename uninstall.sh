#!/usr/bin/env bash
# Remove hello-plymouth from Plymouth and restore the previously active theme.
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SCRIPT="$HERE/deploy/uninstall_root.sh"

if [ "$(id -u)" = "0" ]; then
    exec "$SCRIPT" "$@"
elif command -v pkexec >/dev/null 2>&1; then
    exec pkexec "$SCRIPT" "$@"
else
    exec sudo "$SCRIPT" "$@"
fi
