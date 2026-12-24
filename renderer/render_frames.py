#!/usr/bin/env python3
"""Offline frame baker for the hello-plymouth splash.

Renders the transparent liquid-glass "hello" animation to frames driven by the
boot-progress curve in curve.py, and packs them into the .bin container read
by the Plymouth plugin.

Usage examples:
    # preview mock screens (wallpaper + glass word) for visual tuning
    python3 render_frames.py preview --wallpaper assets/wallpaper_default.jpg --outdir build/preview

    # bake all frames + container
    python3 render_frames.py bake --out build/frames.bin --screen 2560x1600 \
        --frames 121 --wallpaper assets/wallpaper_default.jpg
"""
import argparse
import json
import os
import sys
import time

import numpy as np
from PIL import Image

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import curve  # noqa: E402
import palette as palette_mod  # noqa: E402
from container import pack_container, premult_rgba_to_argb_u32  # noqa: E402
from egl_gl import EGLGL  # noqa: E402

SHADER_DIR = os.path.join(HERE, 'shader')
ASSETS = os.path.normpath(os.path.join(HERE, '..', 'assets'))

_preview_qs = (0.06, 0.34, 0.62, 0.93, 1.0)


def overlay_size(screen_w, screen_h, size_pct=55.0):
    """Canvas overlay size in screen pixels for a glyph width of size_pct% of the screen."""
    glyph_aspect = curve.GLYPH_W / curve.GLYPH_H
    pct = max(20.0, min(90.0, float(size_pct)))
    target_w = min(screen_w * pct / 100.0, screen_h * 0.85 * glyph_aspect)
    scale = target_w / curve.GLYPH_W
    fw = int(round(curve.CANVAS_W * scale))
    fh = int(round(curve.CANVAS_H * scale))
    return fw, fh


class FrameRenderer:
    def __init__(self, width, height):
        self.width = width
        self.height = height
        with open(os.path.join(SHADER_DIR, 'hello_transparent.vert')) as f:
            vs = f.read()
        with open(os.path.join(SHADER_DIR, 'hello_transparent.frag')) as f:
            fs = f.read()
        self.gl = EGLGL()
        self.prog = self.gl.build_program(vs, fs)
        map_rgb = np.array(Image.open(os.path.join(ASSETS, 'hello_map.png')).convert('RGB'))
        self.map_tex = self.gl.texture_rgb(map_rgb)
        self.target_tex, self.fbo = self.gl.make_target(width, height)
        u = self.gl.uniform
        self.loc = {n: u(self.prog, n) for n in (
            'uSize', 'uMap', 'uZoom', 'uProgress', 'uSweep',
            'uTint', 'uTintDeep', 'uTintLight')}
        self.gl.glUseProgram(self.prog)
        self.gl.glUniform1i(self.loc['uMap'], 0)

    def render_state(self, st, pal):
        g = self.gl
        g.glUseProgram(self.prog)
        g.glUniform2f(self.loc['uSize'], float(self.width), float(self.height))
        g.glUniform1f(self.loc['uZoom'], float(st['zoom']))
        g.glUniform1f(self.loc['uProgress'], float(st['progress']))
        g.glUniform1f(self.loc['uSweep'], float(st['sweep']))
        g.glUniform3f(self.loc['uTint'], *[float(c) for c in pal['tint']])
        g.glUniform3f(self.loc['uTintDeep'], *[float(c) for c in pal['tint_deep']])
        g.glUniform3f(self.loc['uTintLight'], *[float(c) for c in pal['tint_light']])
        g.glActiveTexture(0x84C0)  # GL_TEXTURE0
        g.glBindTexture(0x0DE1, self.map_tex)
        g.glBindFramebuffer(0x8D40, self.fbo)
        g.glViewport(0, 0, self.width, self.height)
        g.draw_fullscreen()
        return g.render_to_rgba(self.fbo, self.width, self.height)

    def render_q(self, q, pal):
        return self.render_state(curve.state_at(q), pal)


def save_premult_png(frame_premult, path):
    """Straight-alpha RGBA PNG for inspection (unpremultiplied)."""
    f = frame_premult.astype(np.float32)
    a = f[..., 3:4] / 255.0
    rgb = np.where(a > 1e-4, f[..., :3] / np.maximum(a, 1e-4), 0.0)
    rgb = np.clip(rgb, 0, 255).astype(np.uint8)
    out = np.dstack([rgb, frame_premult[..., 3]])
    Image.fromarray(out, 'RGBA').save(path)


def cover_crop(img, w, h):
    iw, ih = img.size
    scale = max(w / iw, h / ih)
    nw, nh = int(np.ceil(iw * scale)), int(np.ceil(ih * scale))
    img = img.resize((nw, nh), Image.LANCZOS)
    left = (nw - w) // 2
    top = (nh - h) // 2
    return img.crop((left, top, left + w, top + h))


def composite_mock(renderer_cls, q, pal, wallpaper_path, screen_w, screen_h,
                   mock_w=960, overlay_size_override=None, size_pct=55.0):
    """Render one full-screen mock: wallpaper + transparent glass frame."""
    mock_h = int(round(mock_w * screen_h / screen_w))
    fw, fh = overlay_size_override or overlay_size(screen_w, screen_h, size_pct)
    mfw = max(8, int(round(fw * mock_w / screen_w)))
    mfh = max(8, int(round(fh * mock_w / screen_w)))
    r = renderer_cls(mfw, mfh)
    frame = r.render_q(q, pal)  # premult RGBA
    bg = cover_crop(Image.open(wallpaper_path).convert('RGB'), mock_w, mock_h)
    bg_arr = np.array(bg).astype(np.float32)
    x0 = (mock_w - mfw) // 2
    y0 = int(round(mock_h * 0.492 - mfh / 2.0))
    # clip if overlay partially off-screen
    sx0 = max(0, -x0)
    sy0 = max(0, -y0)
    dx0 = max(0, x0)
    dy0 = max(0, y0)
    cw = min(mfw - sx0, mock_w - dx0)
    ch = min(mfh - sy0, mock_h - dy0)
    f = frame[sy0:sy0 + ch, sx0:sx0 + cw].astype(np.float32)
    a = f[..., 3:4] / 255.0
    region = bg_arr[dy0:dy0 + ch, dx0:dx0 + cw]
    bg_arr[dy0:dy0 + ch, dx0:dx0 + cw] = f[..., :3] + region * (1.0 - a)
    return Image.fromarray(np.clip(bg_arr, 0, 255).astype(np.uint8), 'RGB')


def cmd_preview(args):
    os.makedirs(args.outdir, exist_ok=True)
    pal = palette_mod.resolve_palette(args.wallpaper, args.extract_color) if args.extract_color \
        else palette_mod.DEFAULT_PALETTE
    if args.palette_json:
        pal = json.loads(args.palette_json)
    if args.tint:
        pal = palette_mod.palette_from_base(palette_mod.hex_to_rgb(args.tint), source='custom')
    sw, sh = [int(x) for x in args.screen.split('x')]
    t0 = time.time()
    for q in _preview_qs:
        img = composite_mock(lambda w, h: FrameRenderer(w, h), q, pal,
                             args.wallpaper, sw, sh, mock_w=args.mock_w, size_pct=args.size_pct)
        path = os.path.join(args.outdir, 'preview_q%03d.png' % round(q * 100))
        img.save(path)
        print('saved', path, img.size)
    print('palette:', json.dumps(pal))
    print('preview done in %.2fs' % (time.time() - t0))


def cmd_bake(args):
    sw, sh = [int(x) for x in args.screen.split('x')]
    if args.wallpaper and os.path.exists(args.wallpaper):
        pal = palette_mod.resolve_palette(args.wallpaper, args.extract_color)
    else:
        pal = palette_mod.DEFAULT_PALETTE
    if args.tint:
        pal = palette_mod.palette_from_base(palette_mod.hex_to_rgb(args.tint), source='custom')
    if args.palette_json:
        pal = json.loads(args.palette_json)
    fw, fh = overlay_size(sw, sh, args.size_pct)
    n = args.frames
    t0 = time.time()
    r = FrameRenderer(fw, fh)
    frames = []
    for i in range(n):
        q = i / (n - 1) if n > 1 else 0.0
        frames.append(premult_rgba_to_argb_u32(r.render_q(q, pal)))
    t_render = time.time() - t0
    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    info = pack_container(args.out, frames, sw, sh)
    elapsed = time.time() - t0
    meta = dict(info, screen=[sw, sh], frames=n, size_pct=args.size_pct, palette=pal,
                render_seconds=round(t_render, 2), total_seconds=round(elapsed, 2))
    with open(os.path.splitext(args.out)[0] + '_meta.json', 'w') as fp:
        json.dump(meta, fp, indent=2)
    print('baked %d frames %dx%d into %s: %.1f MB container (%.1f MB raw) in %.1fs' % (
        n, fw, fh, args.out, info['bytes'] / 1e6, info['raw_bytes'] / 1e6, elapsed))
    print('palette:', json.dumps(pal))
    return meta


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest='cmd', required=True)

    p = sub.add_parser('preview')
    p.add_argument('--wallpaper', default=os.path.join(ASSETS, 'wallpaper_default.jpg'))
    p.add_argument('--outdir', default=os.path.join(HERE, '..', 'build', 'preview'))
    p.add_argument('--screen', default='2560x1600')
    p.add_argument('--mock-w', type=int, default=960)
    p.add_argument('--extract-color', action='store_true')
    p.add_argument('--tint', default='')
    p.add_argument('--palette-json', default='')
    p.add_argument('--size-pct', type=float, default=55.0)
    p.set_defaults(fn=cmd_preview)

    b = sub.add_parser('bake')
    b.add_argument('--out', default=os.path.join(HERE, '..', 'build', 'frames.bin'))
    b.add_argument('--screen', default='2560x1600')
    b.add_argument('--frames', type=int, default=121)
    b.add_argument('--wallpaper', default='')
    b.add_argument('--extract-color', action='store_true')
    b.add_argument('--tint', default='')
    b.add_argument('--palette-json', default='')
    b.add_argument('--size-pct', type=float, default=55.0)
    b.set_defaults(fn=cmd_bake)

    args = ap.parse_args()
    args.fn(args)


if __name__ == '__main__':
    main()
