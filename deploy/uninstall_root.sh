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

set_plymouthd_theme() {
    local theme="$1" conf="/etc/plymouth/plymouthd.conf" tmp
    mkdir -p /etc/plymouth
    if [ ! -f "$conf" ]; then
        printf '[Daemon]\nTheme=%s\n' "$theme" > "$conf"
        return 0
    fi
    tmp="$(mktemp)"
    awk -v theme="$theme" '
        { lines[NR] = $0 }
        END {
            done = 0
            for (i = 1; i <= NR; i++) {
                if (lines[i] ~ /^[[:space:]]*Theme[[:space:]]*=/) continue
                print lines[i]
                if (!done && lines[i] ~ /^[[:space:]]*\[Daemon\][[:space:]]*$/) {
                    print "Theme=" theme
                    done = 1
                }
            }
            if (!done) {
                print "[Daemon]"
                print "Theme=" theme
            }
        }' "$conf" > "$tmp"
    cat "$tmp" > "$conf"
    rm -f "$tmp"
}

rebuild_initramfs() {
    if command -v update-initramfs >/dev/null 2>&1; then
        update-initramfs -u -k "$(uname -r)" 2>/dev/null || update-initramfs -u
    elif command -v dracut >/dev/null 2>&1; then
        dracut -f
    elif command -v mkinitcpio >/dev/null 2>&1; then
        mkinitcpio -P
    elif command -v mkinitfs >/dev/null 2>&1; then
        mkinitfs
    else
        echo "warning: cannot find a tool to rebuild the initramfs" >&2
    fi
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
        PREV_FILE="/usr/share/plymouth/themes/$PREV/$PREV.plymouth"
        if command -v plymouth-set-default-theme >/dev/null 2>&1; then
            if ! plymouth-set-default-theme -R "$PREV"; then
                plymouth-set-default-theme "$PREV"
                set_plymouthd_theme "$PREV"
                rebuild_initramfs
            fi
        elif command -v update-alternatives >/dev/null 2>&1; then
            update-alternatives --set default.plymouth "$PREV_FILE" >/dev/null 2>&1 || {
                update-alternatives --install /usr/share/plymouth/themes/default.plymouth \
                    default.plymouth "$PREV_FILE" 200 >/dev/null
                update-alternatives --set default.plymouth "$PREV_FILE" >/dev/null
            }
            set_plymouthd_theme "$PREV"
            rebuild_initramfs
        fi
    else
        echo "warning: no remembered previous theme; removing theme files only" >&2
    fi
    # drop our alternative entry after switching away
    if command -v update-alternatives >/dev/null 2>&1 && [ -n "${PREV:-}" ]; then
        update-alternatives --remove default.plymouth "/usr/share/plymouth/themes/$THEME/$THEME.plymouth" >/dev/null 2>&1 || true
    fi
fi

# remove the optional boot chime service/files
CHIME_DIR="$ROOT/usr/local/share/sounds"
CHIME_SCRIPT="$ROOT/usr/local/libexec/boot-chime"
CHIME_UNIT="$ROOT/etc/systemd/system/boot-chime.service"
HAD_CHIME=0
if [ -f "$CHIME_UNIT" ]; then
    HAD_CHIME=1
    if [ -z "$ROOT" ] && command -v systemctl >/dev/null 2>&1; then
        systemctl disable boot-chime.service >/dev/null 2>&1 || true
    fi
fi
rm -f "$CHIME_UNIT" "$CHIME_SCRIPT" "$CHIME_DIR/boot-chime.wav"
if [ -z "$ROOT" ] && [ "$HAD_CHIME" = "1" ] && command -v systemctl >/dev/null 2>&1; then
    systemctl daemon-reload || true
fi
rmdir "$CHIME_DIR" 2>/dev/null || true

rm -rf "$SYSDIR" "$STATE_DIR"
[ -n "$PLUG" ] && rm -f "$PLUG"
echo "uninstalled hello-plymouth"
