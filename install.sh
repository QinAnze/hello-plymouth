#!/usr/bin/env bash
# hello-plymouth installer:
#   1. dependency check (and optional apt install of missing build packages)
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
            sed -n '2,10p' "$0"; exit 0 ;;
    esac
done

say()  { printf '\033[1;34m==>\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[!]\033[0m %s\n' "$*"; }
die()  { printf '\033[1;31m[x]\033[0m %s\n' "$*" >&2; exit 1; }

APT_PKGS=()

need_cmd() {
    command -v "$1" >/dev/null 2>&1 || { warn "missing command: $1"; return 1; }
}
need_pc() {
    pkg-config --exists "$1" 2>/dev/null || { warn "missing pkg-config module: $1"; return 1; }
}
need_py() {
    python3 -c "import $1" >/dev/null 2>&1 || { warn "missing python module: $1"; return 1; }
}

say "checking build dependencies"
MISSING=0
need_cmd gcc || { APT_PKGS+=(build-essential); MISSING=1; }
need_cmd make || { APT_PKGS+=(build-essential); MISSING=1; }
need_cmd pkg-config || { APT_PKGS+=(pkg-config); MISSING=1; }
need_pc ply-splash-core || { APT_PKGS+=(libplymouth-dev); MISSING=1; }
need_pc cairo || { APT_PKGS+=(libcairo2-dev); MISSING=1; }
[ -f /usr/include/zlib.h ] || { APT_PKGS+=(zlib1g-dev); MISSING=1; }
need_cmd python3 || die "python3 is required"
need_py numpy || { APT_PKGS+=(python3-numpy); MISSING=1; }
need_py PIL || { APT_PKGS+=(python3-pil); MISSING=1; }
# headless EGL rendering (runtime libs)
if ! ldconfig -p 2>/dev/null | grep -q 'libEGL\.so\.1' || ! ldconfig -p 2>/dev/null | grep -q 'libGLESv2\.so\.2'; then
    APT_PKGS+=(libegl1 libgles2)
    MISSING=1
fi

if [ "$MISSING" = "1" ]; then
    if [ "${#APT_PKGS[@]}" -gt 0 ] && command -v apt-get >/dev/null 2>&1; then
        # dedupe
        mapfile -t APT_PKGS < <(printf '%s\n' "${APT_PKGS[@]}" | awk '!seen[$0]++')
        say "installing missing packages: ${APT_PKGS[*]}"
        if [ "$(id -u)" = "0" ]; then
            apt-get update -q && apt-get install -y -q "${APT_PKGS[@]}"
        elif command -v sudo >/dev/null 2>&1; then
            sudo apt-get update -q && sudo apt-get install -y -q "${APT_PKGS[@]}"
        else
            die "missing dependencies (${APT_PKGS[*]}) and neither root nor sudo available"
        fi
    else
        die "missing dependencies and no apt-get available; please install: plymouth dev headers, cairo dev, zlib dev, python3-numpy, python3-pil, EGL/GLES libs, gcc/make/pkg-config"
    fi
    # re-check critical ones
    pkg-config --exists ply-splash-core 2>/dev/null || die "ply-splash-core headers still missing (libplymouth-dev)"
    python3 -c "import numpy, PIL" || die "python3 numpy/PIL still missing"
fi
say "dependencies OK"

if command -v matugen >/dev/null 2>&1; then
    say "matugen found: $(command -v matugen)"
else
    warn "matugen not found - GUI will offer a built-in colour extractor as fallback"
fi

say "building Plymouth plugin"
make -C plugin clean >/dev/null 2>&1 || true
make -C plugin
[ -f build/hello-plymouth.so ] || die "plugin build failed"
say "plugin built: build/hello-plymouth.so"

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

say "launching deployment GUI"
GUI_ARGS=(--port "${HELLO_PLYMOUTH_PORT:-8737}")
[ "$NO_BROWSER" = "1" ] && GUI_ARGS+=(--no-browser)
exec python3 gui/server.py "${GUI_ARGS[@]}"
