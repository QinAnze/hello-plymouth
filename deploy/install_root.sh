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
    for d in /usr/lib/plymouth /usr/lib64/plymouth /usr/lib/*-linux-gnu*/plymouth; do
        if [ -d "$ROOT$d" ] || [ -d "$d" ]; then
            echo "${d#$ROOT}"
            return 0
        fi
    done
    return 1
}

# write Theme=<name> into [Daemon] of /etc/plymouth/plymouthd.conf, keeping other keys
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
        echo "error: cannot find a tool to rebuild the initramfs (update-initramfs/dracut/mkinitcpio/mkinitfs)" >&2
        return 1
    fi
}

# verify that the new theme really became active
check_activation() {
    local active="" conf_theme=""
    if [ -e /etc/alternatives/default.plymouth ]; then
        active="$(basename "$(readlink -f /etc/alternatives/default.plymouth 2>/dev/null || true)" .plymouth)"
    fi
    if [ -f /etc/plymouth/plymouthd.conf ]; then
        conf_theme="$(sed -n 's/^[[:space:]]*Theme[[:space:]]*=[[:space:]]*//p' /etc/plymouth/plymouthd.conf | head -1)"
    fi
    if [ "$active" = "$THEME" ] || [ "$conf_theme" = "$THEME" ]; then
        echo "activated plymouth theme: $THEME (alternatives='$active', plymouthd.conf='$conf_theme')"
        return 0
    fi
    echo "error: theme was copied but activation did not take effect (alternatives='$active', plymouthd.conf='$conf_theme')" >&2
    return 1
}

# verify that the theme and plugin made it into the initramfs (best effort, Debian/Ubuntu)
check_initramfs() {
    local img="/boot/initrd.img-$(uname -r)"
    if command -v lsinitramfs >/dev/null 2>&1 && [ -f "$img" ]; then
        local list
        list="$(lsinitramfs "$img" 2>/dev/null || true)"
        if [ -n "$list" ]; then
            if ! printf '%s\n' "$list" | grep -q "themes/$THEME"; then
                echo "error: initramfs $img does not contain themes/$THEME - initramfs rebuild failed?" >&2
                return 1
            fi
            if ! printf '%s\n' "$list" | grep -q "hello-plymouth.so"; then
                echo "error: initramfs $img does not contain hello-plymouth.so - plugin missing from initramfs" >&2
                return 1
            fi
            echo "initramfs $img contains theme $THEME and hello-plymouth.so"
        fi
    fi
    return 0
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
    echo "activating plymouth theme and rebuilding initramfs (this can take a moment)..."
    if command -v plymouth-set-default-theme >/dev/null 2>&1; then
        # Fedora / Arch / openSUSE / ... upstream helper
        if ! plymouth-set-default-theme -R "$THEME"; then
            plymouth-set-default-theme "$THEME"
            set_plymouthd_theme "$THEME"
            rebuild_initramfs
        fi
    elif command -v update-alternatives >/dev/null 2>&1; then
        # Debian / Ubuntu: plymouth-set-default-theme is not shipped; themes are
        # registered as the "default.plymouth" alternative and plymouthd.conf
        TARGET="$SYSDIR/$THEME.plymouth"
        update-alternatives --install /usr/share/plymouth/themes/default.plymouth \
            default.plymouth "$TARGET" 300 >/dev/null
        update-alternatives --set default.plymouth "$TARGET" >/dev/null
        set_plymouthd_theme "$THEME"
        rebuild_initramfs
    else
        echo "error: neither plymouth-set-default-theme nor update-alternatives is available; cannot activate theme" >&2
        exit 1
    fi
    check_activation
    check_initramfs
else
    echo "[root=$ROOT] skipped theme switch & initramfs rebuild (test mode)"
fi

# ---------------------------------------------------------------------------
# optional boot chime service (staged when the GUI checkbox is enabled)
# ---------------------------------------------------------------------------
SOUND_DIR="$ROOT/usr/local/share/sounds"
CHIME_SCRIPT="$ROOT/usr/local/libexec/boot-chime"
CHIME_UNIT="$ROOT/etc/systemd/system/boot-chime.service"

if [ -f "$STAGING/boot-chime.wav" ] && [ -f "$STAGING/boot-chime.sh" ] && [ -f "$STAGING/boot-chime.service" ]; then
    mkdir -p "$SOUND_DIR" "$(dirname "$CHIME_SCRIPT")" "$(dirname "$CHIME_UNIT")"
    install -m 644 "$STAGING/boot-chime.wav" "$SOUND_DIR/boot-chime.wav"
    install -m 755 "$STAGING/boot-chime.sh" "$CHIME_SCRIPT"
    install -m 644 "$STAGING/boot-chime.service" "$CHIME_UNIT"
    if [ -z "$ROOT" ] && command -v systemctl >/dev/null 2>&1; then
        systemctl daemon-reload
        systemctl enable boot-chime.service >/dev/null 2>&1 || true
    fi
    touch "$STATE_DIR/sound-installed"
    echo "boot chime installed and enabled: $SOUND_DIR/boot-chime.wav (boot-chime.service)"
else
    if [ -f "$CHIME_UNIT" ] || [ -f "$CHIME_SCRIPT" ] || [ -f "$SOUND_DIR/boot-chime.wav" ] || [ -f "$STATE_DIR/sound-installed" ]; then
        if [ -z "$ROOT" ] && command -v systemctl >/dev/null 2>&1; then
            systemctl disable boot-chime.service >/dev/null 2>&1 || true
        fi
        rm -f "$CHIME_UNIT" "$CHIME_SCRIPT" "$SOUND_DIR/boot-chime.wav" "$STATE_DIR/sound-installed"
        if [ -z "$ROOT" ] && command -v systemctl >/dev/null 2>&1; then
            systemctl daemon-reload || true
        fi
        echo "boot chime disabled and removed"
    fi
fi

echo "deployed: $SYSDIR (plugin: $PLUGDIR/hello-plymouth.so)"
