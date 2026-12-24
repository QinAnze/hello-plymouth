#!/usr/bin/env python3
"""Prepare a staged Plymouth theme (user side, no root needed).

Given a wallpaper image, colour mode and frame count, this renders the
transparent glass "hello" frames, converts the wallpaper to PNG, writes the
.plymouth theme file and records the chosen palette.

Usage:
    python3 deploy/build_theme.py --wallpaper assets/wallpaper_default.jpg \
        --outdir build/staging [--extract-color] [--tint '#7fb2ff'] [--frames 121]
"""
import argparse
import glob
import json
import os
import re
import shutil
import sys
import time

import numpy as np
from PIL import Image

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.join(ROOT, 'renderer'))

import curve  # noqa: E402
import palette as palette_mod  # noqa: E402
import render_frames as rf  # noqa: E402
from container import pack_container, premult_rgba_to_argb_u32  # noqa: E402

THEME_NAME = 'hello-plymouth'
SYSTEM_THEME_DIR = '/usr/share/plymouth/themes/hello-plymouth'


def detect_screen():
    """Best guess of the firmware/early-KMS resolution from DRM preferred modes."""
    candidates = []
    for status_path in sorted(glob.glob('/sys/class/drm/card*-*/status')):
        try:
            if open(status_path).read().strip() != 'connected':
                continue
        except OSError:
            continue
        modes_path = os.path.join(os.path.dirname(status_path), 'modes')
        try:
            modes = open(modes_path).read().split()
        except OSError:
            continue
        if not modes:
            continue
        m = re.match(r'(\d+)x(\d+)', modes[0])
        if not m:
            continue
        w, h = int(m.group(1)), int(m.group(2))
        # prefer internal panels (eDP/LVDS/DSI) when present
        name = os.path.basename(os.path.dirname(status_path))
        internal = any(k in name for k in ('eDP', 'LVDS', 'DSI'))
        candidates.append((0 if internal else 1, w * h, w, h, name))
    if not candidates:
        return 1920, 1080, 'fallback'
    candidates.sort()
    _, _, w, h, name = candidates[0]
    return w, h, name


def convert_wallpaper(src_path, dst_png, screen_w, screen_h, max_width=2560):
    """Cover-crop to the screen aspect and save a PNG for Plymouth's cairo loader."""
    img = Image.open(src_path).convert('RGB')
    iw, ih = img.size
    target_w = min(screen_w, max_width)
    target_h = int(round(target_w * screen_h / screen_w))
    scale = max(target_w / iw, target_h / ih)
    nw, nh = int(np.ceil(iw * scale)), int(np.ceil(ih * scale))
    img = img.resize((nw, nh), Image.LANCZOS)
    left = (nw - target_w) // 2
    top = (nh - target_h) // 2
    img = img.crop((left, top, left + target_w, top + target_h))
    img.save(dst_png, optimize=True)
    return target_w, target_h


def write_plymouth_file(path, image_dir=SYSTEM_THEME_DIR, smooth_tau=0.22, settle_tau=0.075,
                        tick_ms=16):
    txt = f"""[Plymouth Theme]
Name=Hello Liquid Glass
Description=Transparent liquid glass "hello" drawn as boot progresses
ModuleName={THEME_NAME}

[hello-plymouth]
ImageDir={image_dir}
Wallpaper={image_dir}/wallpaper.png
Frames={image_dir}/frames.bin
SmoothTau={smooth_tau}
SettleTau={settle_tau}
TickMs={tick_ms}
VerticalAlign=0.492
"""
    with open(path, 'w') as f:
        f.write(txt)


def build_theme(wallpaper, outdir, extract_color=False, tint_hex='', screen=None,
                frames=181, log=print, size_pct=55.0):
    t0 = time.time()
    os.makedirs(outdir, exist_ok=True)
    if screen:
        sw, sh = screen
        screen_src = 'manual'
    else:
        sw, sh, screen_src = detect_screen()
    log('screen: %dx%d (%s)' % (sw, sh, screen_src))

    # palette
    if tint_hex:
        pal = palette_mod.palette_from_base(palette_mod.hex_to_rgb(tint_hex), source='custom')
        log('palette: custom %s' % tint_hex)
    elif extract_color:
        pal = palette_mod.resolve_palette(wallpaper, True)
        log('palette: %s (%s)' % (pal['name'], pal['source']))
    else:
        pal = dict(palette_mod.DEFAULT_PALETTE)
        log('palette: ice-blue (default)')

    # wallpaper -> png
    wp_png = os.path.join(outdir, 'wallpaper.png')
    ww, wh = convert_wallpaper(wallpaper, wp_png, sw, sh)
    log('wallpaper.png %dx%d (%.1f MB)' % (ww, wh, os.path.getsize(wp_png) / 1e6))

    # frames
    fw, fh = rf.overlay_size(sw, sh, size_pct)
    log('text size: %g%% of screen width' % float(size_pct))
    log('rendering %d frames at %dx%d for %dx%d ...' % (frames, fw, fh, sw, sh))
    r = rf.FrameRenderer(fw, fh)
    log('renderer: %s | %s' % r.gl.info())
    frs = []
    for i in range(frames):
        q = i / (frames - 1) if frames > 1 else 0.0
        frs.append(premult_rgba_to_argb_u32(r.render_q(q, pal)))
    bin_path = os.path.join(outdir, 'frames.bin')
    info = pack_container(bin_path, frs, sw, sh)
    log('frames.bin: %d frames, %.1f MB (raw %.0f MB)' % (
        frames, info['bytes'] / 1e6, info['raw_bytes'] / 1e6))

    # theme config
    write_plymouth_file(os.path.join(outdir, 'hello-plymouth.plymouth'))
    plugin_so = os.path.join(ROOT, 'build', 'hello-plymouth.so')
    if os.path.exists(plugin_so):
        shutil.copy2(plugin_so, os.path.join(outdir, 'hello-plymouth.so'))
    else:
        log('warning: build/hello-plymouth.so not found - run install.sh (or make -C plugin) before deploying')
    meta = {
        'screen': [sw, sh], 'screen_source': screen_src, 'frames': frames,
        'size_pct': float(size_pct),
        'frame_size': [fw, fh], 'container_bytes': info['bytes'],
        'palette': pal, 'wallpaper_src': os.path.abspath(wallpaper),
        'tint_hex': tint_hex or '', 'extract_color': bool(extract_color),
    }
    with open(os.path.join(outdir, 'theme_meta.json'), 'w') as f:
        json.dump(meta, f, indent=2)
    log('theme staged in %s (%.1fs)' % (outdir, time.time() - t0))
    return meta


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--wallpaper', required=True)
    ap.add_argument('--outdir', default=os.path.join(ROOT, 'build', 'staging'))
    ap.add_argument('--extract-color', action='store_true')
    ap.add_argument('--tint', default='')
    ap.add_argument('--frames', type=int, default=181)
    ap.add_argument('--screen', default='')
    ap.add_argument('--size-pct', type=float, default=55.0)
    a = ap.parse_args()
    screen = None
    if a.screen:
        w, h = a.screen.lower().split('x')
        screen = (int(w), int(h))
    build_theme(a.wallpaper, a.outdir, a.extract_color, a.tint, screen, a.frames,
                size_pct=a.size_pct)


if __name__ == '__main__':
    main()
