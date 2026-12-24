#!/usr/bin/env bash
# Remove the hello-plymouth theme and restore the previous default theme.
# Usage: uninstall_root.sh [--root <prefix>]
set -euo pipefail

ROOT=""
if [ "${1:-}" = "--root" ]; then
    ROOT="${2%/}"
fi

THEME="hello-plymouth"
STATE_DIR="$ROOT/var/lib/hello-plymouth"
SYSDIR="$ROOT/usr/share/plymouth/themes/$THEME"
PLUG=""
for d in /usr/lib/x86_64-linux-gnu/plymouth /usr/lib/plymouth /usr/lib64/plymouth; do
    if [ -d "$ROOT$d" ]; then PLUG="$ROOT$d/hello-plymouth.so"; break; fi
done

PREV=""
if [ -f "$STATE_DIR/previous-theme" ]; then
    PREV="$(cat "$STATE_DIR/previous-theme")"
fi

if [ -z "$ROOT" ]; then
    if [ -n "$PREV" ] && [ "$PREV" != "$THEME" ] && [ -f "/usr/share/plymouth/themes/$PREV/$PREV.plymouth" ]; then
        echo "restoring previous plymouth theme: $PREV"
        if plymouth-set-default-theme -R "$PREV"; then
            :
        else
            plymouth-set-default-theme "$PREV"
            if command -v update-initramfs >/dev/null 2>&1; then update-initramfs -u; fi
        fi
    else
        echo "warning: no remembered previous theme; removing theme files only" >&2
    fi
fi

rm -rf "$SYSDIR" "$STATE_DIR"
[ -n "$PLUG" ] && rm -f "$PLUG"
echo "uninstalled hello-plymouth"
