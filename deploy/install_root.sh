#!/usr/bin/env bash
# Install the staged hello-plymouth theme (run as root, e.g. via pkexec).
# Usage: install_root.sh <staging_dir> [--root <prefix>]
set -euo pipefail

STAGING="${1:?usage: install_root.sh <staging_dir> [--root <prefix>]}"
shift || true
ROOT=""
if [ "${1:-}" = "--root" ]; then
    ROOT="${2%/}"
fi

THEME="hello-plymouth"

PLUGDIR=""
for d in /usr/lib/x86_64-linux-gnu/plymouth /usr/lib/plymouth /usr/lib64/plymouth; do
    if [ -d "$d" ]; then PLUGDIR="$d"; break; fi
done
if [ -z "$PLUGDIR" ]; then
    echo "error: cannot find the plymouth plugin directory" >&2
    exit 1
fi

SYSDIR="$ROOT/usr/share/plymouth/themes/$THEME"
PLUGDIR="$ROOT$PLUGDIR"
STATE_DIR="$ROOT/var/lib/hello-plymouth"

mkdir -p "$SYSDIR" "$STATE_DIR" "$PLUGDIR"

# remember the theme that was active before our first install
if [ -z "$ROOT" ] && [ ! -f "$STATE_DIR/previous-theme" ]; then
    prev="$(basename "$(readlink -f /etc/alternatives/default.plymouth 2>/dev/null || true)" .plymouth)"
    if [ -n "$prev" ] && [ "$prev" != "$THEME" ]; then
        echo "$prev" > "$STATE_DIR/previous-theme"
        echo "remembered previous plymouth theme: $prev"
    fi
fi

for f in frames.bin wallpaper.png hello-plymouth.plymouth; do
    if [ ! -f "$STAGING/$f" ]; then
        echo "error: missing $STAGING/$f" >&2
        exit 1
    fi
done
if [ ! -f "$STAGING/hello-plymouth.so" ]; then
    echo "error: missing plugin $STAGING/hello-plymouth.so (run install.sh / make -C plugin first)" >&2
    exit 1
fi

cp -f "$STAGING/frames.bin" "$STAGING/wallpaper.png" "$STAGING/hello-plymouth.plymouth" "$SYSDIR/"
cp -f "$STAGING/hello-plymouth.so" "$PLUGDIR/hello-plymouth.so"
chmod 644 "$SYSDIR"/* "$PLUGDIR/hello-plymouth.so"

if [ -z "$ROOT" ]; then
    if command -v plymouth-set-default-theme >/dev/null 2>&1; then
        echo "setting default plymouth theme and rebuilding initramfs (this can take a moment)..."
        if plymouth-set-default-theme -R "$THEME"; then
            :
        else
            plymouth-set-default-theme "$THEME"
            if command -v update-initramfs >/dev/null 2>&1; then
                update-initramfs -u
            elif command -v dracut >/dev/null 2>&1; then
                dracut -f
            elif command -v mkinitcpio >/dev/null 2>&1; then
                mkinitcpio -P
            fi
        fi
    else
        echo "warning: plymouth-set-default-theme not found; theme files copied but not activated" >&2
    fi
else
    echo "[root=$ROOT] skipped theme switch & initramfs rebuild (test mode)"
fi

echo "deployed: $SYSDIR (plugin: $PLUGDIR/hello-plymouth.so)"
