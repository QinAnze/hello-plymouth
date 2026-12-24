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

# ask plymouth itself first (works on every distro / multiarch), then fall back to common paths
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
    local cand
    for d in /usr/lib/plymouth /usr/lib64/plymouth /usr/lib/*-linux-gnu*/plymouth; do
        if [ -d "$ROOT$d" ] || [ -d "$d" ]; then
            echo "${d#$ROOT}"
            return 0
        fi
    done
    return 1
}

PLUGDIR_REL="$(find_plugin_dir || true)"
if [ -z "$PLUGDIR_REL" ]; then
    echo "error: cannot find the plymouth plugin directory" >&2
    exit 1
fi
PLUGDIR="$ROOT${PLUGDIR_REL%/}"
SYSDIR="$ROOT/usr/share/plymouth/themes/$THEME"
STATE_DIR="$ROOT/var/lib/hello-plymouth"

mkdir -p "$SYSDIR" "$STATE_DIR" "$PLUGDIR"

# remember the theme that was active before our first install
if [ ! -f "$STATE_DIR/previous-theme" ]; then
    prev=""
    if [ -z "$ROOT" ] && [ -L /etc/alternatives/default.plymouth ]; then
        prev="$(basename "$(readlink -f /etc/alternatives/default.plymouth 2>/dev/null || true)" .plymouth)"
    fi
    if [ -z "$prev" ] && [ -f "$ROOT/etc/plymouth/plymouthd.conf" ]; then
        prev="$(sed -n 's/^[[:space:]]*Theme[[:space:]]*=[[:space:]]*//p' "$ROOT/etc/plymouth/plymouthd.conf" | head -1)"
    fi
    if [ -z "$prev" ] && [ -e "$ROOT/usr/share/plymouth/themes/default.plymouth" ]; then
        prev="$(basename "$(readlink -f "$ROOT/usr/share/plymouth/themes/default.plymouth" 2>/dev/null || true)" .plymouth)"
    fi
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
# restore SELinux contexts on Fedora/RHEL-like systems
if [ -z "$ROOT" ] && command -v restorecon >/dev/null 2>&1; then
    restorecon -R "$SYSDIR" >/dev/null 2>&1 || true
    restorecon "$PLUGDIR/hello-plymouth.so" >/dev/null 2>&1 || true
fi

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
            elif command -v mkinitfs >/dev/null 2>&1; then
                mkinitfs
            fi
        fi
    else
        echo "warning: plymouth-set-default-theme not found; theme files copied but not activated" >&2
    fi
else
    echo "[root=$ROOT] skipped theme switch & initramfs rebuild (test mode)"
fi

echo "deployed: $SYSDIR (plugin: $PLUGDIR/hello-plymouth.so)"
