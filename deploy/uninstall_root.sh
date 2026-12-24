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

find_plugin_dir() {
    local d=""
    if [ -z "$ROOT" ] && command -v plymouth >/dev/null 2>&1; then
        d="$(plymouth --get-splash-plugin-path 2>/dev/null || true)"
        d="${d%/}"
        if [ -n "$d" ] && [ -d "$d" ]; then
            echo "$d"
            return 0
        fi
    fi
    for d in /usr/lib/plymouth /usr/lib64/plymouth /usr/lib/*-linux-gnu*/plymouth; do
        if [ -d "$ROOT$d" ] || [ -d "$d" ]; then
            echo "${d#$ROOT}"
            return 0
        fi
    done
    return 1
}
PLUGDIR_REL="$(find_plugin_dir || true)"
PLUG=""
if [ -n "$PLUGDIR_REL" ]; then
    PLUG="$ROOT${PLUGDIR_REL%/}/hello-plymouth.so"
fi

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
            if command -v update-initramfs >/dev/null 2>&1; then
                update-initramfs -u
            elif command -v dracut >/dev/null 2>&1; then
                dracut -f
            elif command -v mkinitcpio >/dev/null 2>&1; then
                mkinitcpio -P
            fi
        fi
    else
        echo "warning: no remembered previous theme; removing theme files only" >&2
    fi
fi

rm -rf "$SYSDIR" "$STATE_DIR"
[ -n "$PLUG" ] && rm -f "$PLUG"
echo "uninstalled hello-plymouth"
