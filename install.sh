#!/usr/bin/env bash
# hello-plymouth installer:
#   1. dependency check (auto-installs missing packages via apt/dnf/yum/pacman/zypper/xbps/apk)
#   2. build the Plymouth splash plugin
#   3. smoke-test the offline frame renderer
#   4. open the local deployment GUI (pick wallpaper -> preview -> deploy)
#
# Usage: ./install.sh [--no-browser] [--skip-render-test]
set -euo pipefail

HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$HERE"
NO_BROWSER=0
SKIP_RENDER_TEST=0
for arg in "$@"; do
    case "$arg" in
        --no-browser) NO_BROWSER=1 ;;
        --skip-render-test) SKIP_RENDER_TEST=1 ;;
        -h|--help)
            sed -n '2,9p' "$0"; exit 0 ;;
    esac
done

say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

# ---------------------------------------------------------------------------
# package manager detection & package-name table
# ---------------------------------------------------------------------------
PMID=""
if   command -v apt-get >/dev/null 2>&1; then PMID=apt
elif command -v dnf >/dev/null 2>&1; then PMID=dnf
elif command -v yum >/dev/null 2>&1; then PMID=yum
elif command -v pacman >/dev/null 2>&1; then PMID=pacman
elif command -v zypper >/dev/null 2>&1; then PMID=zypper
elif command -v xbps-install >/dev/null 2>&1; then PMID=xbps
elif command -v apk >/dev/null 2>&1; then PMID=apk
fi

# logical dependency id -> native package names for the detected package manager
pm_pkg() {
    local id="$1"
    case "$PMID" in
        apt)
            case "$id" in
                toolchain)   echo "build-essential" ;;
                pkgconfig)   echo "pkg-config" ;;
                plymouth_dev) echo "libplymouth-dev" ;;
                cairo_dev)   echo "libcairo2-dev" ;;
                zlib_dev)    echo "zlib1g-dev" ;;
                numpy)       echo "python3-numpy" ;;
                pillow)      echo "python3-pil" ;;
                egl)         echo "libegl1 libgles2" ;;
            esac ;;
        dnf|yum)
            case "$id" in
                toolchain)   echo "gcc make" ;;
                pkgconfig)   echo "pkgconf-pkg-config" ;;
                plymouth_dev) echo "plymouth-devel" ;;
                cairo_dev)   echo "cairo-devel" ;;
                zlib_dev)    echo "zlib-devel" ;;
                numpy)       echo "python3-numpy" ;;
                pillow)      echo "python3-pillow" ;;
                egl)         echo "mesa-libEGL mesa-libGLES" ;;
            esac ;;
        pacman)
            case "$id" in
                toolchain)   echo "base-devel" ;;
                pkgconfig)   echo "pkgconf" ;;
                plymouth_dev) echo "plymouth" ;;
                cairo_dev)   echo "cairo" ;;
                zlib_dev)    echo "zlib" ;;
                numpy)       echo "python-numpy" ;;
                pillow)      echo "python-pillow" ;;
                egl)         echo "mesa" ;;
            esac ;;
        zypper)
            case "$id" in
                toolchain)   echo "gcc make" ;;
                pkgconfig)   echo "pkgconf-pkg-config" ;;
                plymouth_dev) echo "plymouth-devel" ;;
                cairo_dev)   echo "cairo-devel" ;;
                zlib_dev)    echo "zlib-devel" ;;
                numpy)       echo "python3-numpy" ;;
                pillow)      echo "python3-Pillow" ;;
                egl)         echo "libEGL1 libGLESv2-2" ;;
            esac ;;
        xbps)
            case "$id" in
                toolchain)   echo "base-devel" ;;
                pkgconfig)   echo "pkgconf" ;;
                plymouth_dev) echo "plymouth-devel" ;;
                cairo_dev)   echo "cairo-devel" ;;
                zlib_dev)    echo "zlib-devel" ;;
                numpy)       echo "python3-numpy" ;;
                pillow)      echo "python3-Pillow" ;;
                egl)         echo "mesa" ;;
            esac ;;
        apk)
            case "$id" in
                toolchain)   echo "build-base" ;;
                pkgconfig)   echo "pkgconf" ;;
                plymouth_dev) echo "plymouth-dev" ;;
                cairo_dev)   echo "cairo-dev" ;;
                zlib_dev)    echo "zlib-dev" ;;
                numpy)       echo "py3-numpy" ;;
                pillow)      echo "py3-pillow" ;;
                egl)         echo "mesa-egl mesa-gles" ;;
            esac ;;
    esac
}

hint_manual() {
    warn "请手动安装缺失的构建依赖（以下命令供参考）："
    warn "  Debian/Ubuntu: sudo apt install build-essential pkg-config libplymouth-dev libcairo2-dev zlib1g-dev python3-numpy python3-pil libegl1 libgles2"
    warn "  Fedora/RHEL:   sudo dnf install gcc make pkgconf-pkg-config plymouth-devel cairo-devel zlib-devel python3-numpy python3-pillow mesa-libEGL mesa-libGLES"
    warn "  Arch:          sudo pacman -S --needed base-devel pkgconf plymouth cairo zlib python-numpy python-pillow mesa"
    warn "  openSUSE:      sudo zypper install gcc make pkgconf-pkg-config plymouth-devel cairo-devel zlib-devel python3-numpy python3-Pillow libEGL1 libGLESv2-2"
    warn "  Void:          sudo xbps-install -S base-devel pkgconf plymouth-devel cairo-devel zlib-devel python3-numpy python3-Pillow mesa"
    warn "  Alpine:        sudo apk add build-base pkgconf plymouth-dev cairo-dev zlib-dev py3-numpy py3-pillow mesa-egl mesa-gles"
}

pm_install() {
    local pkgs=("$@")
    [ "${#pkgs[@]}" -gt 0 ] || return 0
    local SUDO=""
    if [ "$(id -u)" != "0" ]; then
        if command -v sudo >/dev/null 2>&1; then
            SUDO="sudo"
        else
            die "缺少依赖（${pkgs[*]}），但当前既不是 root 也没有 sudo"
        fi
    fi
    case "$PMID" in
        apt)    $SUDO apt-get update -q && $SUDO apt-get install -y -q "${pkgs[@]}" ;;
        dnf)    $SUDO dnf install -y "${pkgs[@]}" ;;
        yum)    $SUDO yum install -y "${pkgs[@]}" ;;
        pacman) $SUDO pacman -Sy --needed --noconfirm "${pkgs[@]}" ;;
        zypper) $SUDO zypper --non-interactive install "${pkgs[@]}" ;;
        xbps)   $SUDO xbps-install -Sy "${pkgs[@]}" ;;
        apk)    $SUDO apk add --no-cache "${pkgs[@]}" ;;
        *)      return 1 ;;
    esac
}

# ---------------------------------------------------------------------------
# dependency checks
# ---------------------------------------------------------------------------
say "checking build dependencies (package manager: ${PMID:-unknown})"
need_cmd() { command -v "$1" >/dev/null 2>&1; }
need_pc()  { pkg-config --exists "$1" 2>/dev/null; }
need_py()  { python3 -c "import $1" >/dev/null 2>&1; }

MISSING_IDS=()
add_missing() {
    local id="$1"
    for x in "${MISSING_IDS[@]:-}"; do [ "$x" = "$id" ] && return 0; done
    MISSING_IDS+=("$id")
}

if ! need_cmd gcc || ! need_cmd make; then warn "missing command: gcc/make"; add_missing toolchain; fi
need_cmd pkg-config || { warn "missing command: pkg-config"; add_missing pkgconfig; }
need_cmd python3 || die "python3 is required"
if need_cmd pkg-config; then
    need_pc ply-splash-core || { warn "missing pkg-config module: ply-splash-core (plymouth dev headers)"; add_missing plymouth_dev; }
    need_pc cairo || { warn "missing pkg-config module: cairo"; add_missing cairo_dev; }
else
    add_missing plymouth_dev cairo_dev
fi
[ -f /usr/include/zlib.h ] || { warn "missing header: /usr/include/zlib.h"; add_missing zlib_dev; }
need_py numpy || { warn "missing python module: numpy"; add_missing numpy; }
need_py PIL || { warn "missing python module: PIL (pillow)"; add_missing pillow; }
if ! ldconfig -p 2>/dev/null | grep -q 'libEGL\.so\.1' || ! ldconfig -p 2>/dev/null | grep -q 'libGLESv2\.so\.2'; then
    warn "missing EGL/GLES runtime libraries (libEGL.so.1 / libGLESv2.so.2)"
    add_missing egl
fi

if [ "${#MISSING_IDS[@]}" -gt 0 ]; then
    if [ -z "$PMID" ]; then
        hint_manual
        die "missing dependencies and no supported package manager detected"
    fi
    PKGS=()
    unresolved=0
    for id in "${MISSING_IDS[@]}"; do
        names="$(pm_pkg "$id")"
        if [ -z "$names" ]; then
            warn "don't know the '$id' package name for $PMID"
            unresolved=1
            continue
        fi
        for n in $names; do PKGS+=("$n"); done
    done
    mapfile -t PKGS < <(printf '%s\n' "${PKGS[@]:-}" | awk 'NF && !seen[$0]++')
    if [ "${#PKGS[@]}" -gt 0 ]; then
        say "installing missing packages with $PMID: ${PKGS[*]}"
        pm_install "${PKGS[@]}" || die "package installation failed; install dependencies manually and re-run"
    fi
    [ "$unresolved" = "0" ] || { hint_manual; die "some dependencies could not be installed automatically"; }
    # re-check critical ones
    need_cmd gcc && need_cmd make || die "gcc/make still missing"
    need_cmd pkg-config && need_pc ply-splash-core || die "ply-splash-core headers still missing"
    need_pc cairo || die "cairo dev headers still missing"
    python3 -c "import numpy, PIL" || die "python3 numpy/PIL still missing"
fi
say "dependencies OK"

if command -v matugen >/dev/null 2>&1; then
    say "matugen found: $(command -v matugen)"
else
    warn "matugen not found - GUI will offer a built-in colour extractor as fallback"
fi
if [ "$(id -u)" != "0" ] && ! command -v pkexec >/dev/null 2>&1; then
    warn "pkexec not found - the GUI deploy button needs polkit/pkexec for elevation (or run deploy/install_root.sh as root)"
fi
if ! command -v aplay >/dev/null 2>&1; then
    warn "aplay (alsa-utils) not found - the optional boot chime will not be able to play until it is installed"
fi
if ! command -v plymouth-set-default-theme >/dev/null 2>&1 && ! command -v update-alternatives >/dev/null 2>&1; then
    warn "neither plymouth-set-default-theme nor update-alternatives found - theme activation during deploy may fail"
fi

# ---------------------------------------------------------------------------
# build plugin
# ---------------------------------------------------------------------------
say "building Plymouth plugin"
make -C plugin clean >/dev/null 2>&1 || true
make -C plugin
[ -f build/hello-plymouth.so ] || die "plugin build failed"
say "plugin built: build/hello-plymouth.so"

# ---------------------------------------------------------------------------
# renderer smoke test
# ---------------------------------------------------------------------------
if [ "$SKIP_RENDER_TEST" = "0" ]; then
    say "smoke-testing the offline frame renderer (headless EGL)"
    python3 renderer/render_frames.py preview --outdir build/preview >/dev/null \
        || die "frame renderer failed - check EGL/GLES libraries (Mesa) and permissions"
    [ -f build/preview/preview_q100.png ] || die "renderer produced no preview"
    say "renderer OK: build/preview/preview_q100.png"
    python3 - <<'PY'
import os, sys
sys.path.insert(0, os.path.join(os.getcwd(), 'renderer'))
from render_frames import FrameRenderer
r = FrameRenderer(64, 32)
print('    EGL renderer:', ' | '.join(r.gl.info()))
PY
fi

# ---------------------------------------------------------------------------
# launch GUI
# ---------------------------------------------------------------------------
say "launching deployment GUI"
GUI_ARGS=(--port "${HELLO_PLYMOUTH_PORT:-8737}")
[ "$NO_BROWSER" = "1" ] && GUI_ARGS+=(--no-browser)
exec python3 gui/server.py "${GUI_ARGS[@]}"
