#!/usr/bin/env python3
"""Progress-driven animation curve for the Plymouth hello splash.

The animation is parameterised by the boot progress q in [0, 1] (the same
value Plymouth passes to on_boot_progress).  Every baked frame corresponds to
one q value, so playback is simply: frame = smooth(q) * (N - 1).

Timeline (q axis):
    [0.00, 0.93]  writing: the hand-writing rhythm (same 9-keyframe curve as the
                          KDE version: fast stem, breath, arch, slow e curl,
                          fast l swoops, soft o flourish).  During the first
                          tenth of the progress the word also springs up from
                          the smallest scale (0.12x -> 1.0x, small elastic
                          overshoot) while the first stroke starts to draw.
    [0.93, 1.00]  settle: gentle scale pulse + one light sweep

There is no pen bead / droplet and no shrink-away phase: only the glyph
itself changes, and the word stays complete at q = 1.
"""
import json
import math
import os

HERE = os.path.dirname(os.path.abspath(__file__))
ASSETS = os.path.normpath(os.path.join(HERE, '..', 'assets'))

# ---- choreography on the boot-progress axis ----
Q_WRITE_END = 0.93
Q_ZOOM_END = 0.10              # scale spring finishes after the first 10% of progress
ZOOM_MIN = 0.12
ZOOM_OVERSHOOT = 0.80          # easeOutBack tension; peak scale ~1.023
SETTLE_PULSE = 0.022           # scale swell +2.2% during the settle phase
T_WRITE_TOTAL = 2.90           # length of the hand rhythm, in "hand seconds"

# 9 keyframes: (t0, t1, p0, p1, ease_id) -- identical to the KDE version
# ease ids: 0 linear, 3 inOutQuad, 4 inOutSine, 5 outCubic
TIMELINE = [
    (0.00, 0.10, 0.0000, 0.0120, 5),   # pen lands
    (0.10, 0.48, 0.0120, 0.1639, 4),   # 'h' ascender stem
    (0.48, 0.56, 0.1639, 0.1639, 0),   # short breath before the arch
    (0.56, 0.64, 0.1639, 0.1989, 3),   # glide into the arch
    (0.64, 1.14, 0.1989, 0.4000, 4),   # h arch + rush into e
    (1.14, 1.62, 0.4000, 0.5600, 3),   # e loop: slower through the curl
    (1.62, 2.02, 0.5600, 0.7600, 4),   # first l swoop
    (2.02, 2.42, 0.7600, 0.9100, 4),   # second l swoop
    (2.42, 2.90, 0.9100, 1.0000, 5),   # o loop + tail flourish
]

with open(os.path.join(ASSETS, 'hello_meta.json')) as _f:
    _META = json.load(_f)
    CANVAS_W = float(_META['canvasW'])
    CANVAS_H = float(_META['canvasH'])
    GLYPH_W = float(_META['glyphSize'][0])
    GLYPH_H = float(_META['glyphSize'][1])
    STROKE_W = float(_META['strokeW'])
    RADIUS = float(_META['radius'])
    SDF_MIN = float(_META['sdfMin'])
    SDF_MAX = float(_META['sdfMax'])


def clamp(x, a=0.0, b=1.0):
    return a if x < a else b if x > b else x


def sstep(a, b, x):
    t = clamp((x - a) / (b - a))
    return t * t * (3.0 - 2.0 * t)


def ease(u, kind):
    u = clamp(u)
    if kind == 1:
        return 1.0 - (1.0 - u) ** 2
    if kind == 2:
        return u * u
    if kind == 3:
        return 2.0 * u * u if u < 0.5 else 1.0 - ((-2.0 * u + 2.0) ** 2) / 2.0
    if kind == 4:
        return 0.5 - 0.5 * math.cos(math.pi * u)
    if kind == 5:
        return 1.0 - (1.0 - u) ** 3
    return u


def ease_out_back(u, c1):
    u = clamp(u)
    c3 = c1 + 1.0
    v = u - 1.0
    return 1.0 + c3 * v * v * v + c1 * v * v


def timeline_progress(t):
    """Hand-writing rhythm: local write time (0..2.90 s) -> arc progress."""
    if t <= TIMELINE[0][0]:
        return TIMELINE[0][2]
    for t0, t1, p0, p1, k in TIMELINE:
        if t <= t1:
            return p0 + (p1 - p0) * ease((t - t0) / (t1 - t0), k)
    return 1.0


def state_at(q):
    """Return the render state for boot progress q in [0, 1]."""
    q = clamp(q)
    if q < Q_WRITE_END:
        progress = timeline_progress(q / Q_WRITE_END * T_WRITE_TOTAL)
        if q < Q_ZOOM_END:
            zoom = ZOOM_MIN + (1.0 - ZOOM_MIN) * ease_out_back(q / Q_ZOOM_END, ZOOM_OVERSHOOT)
        else:
            zoom = 1.0
        sweep = -1.0
    else:
        u = (q - Q_WRITE_END) / (1.0 - Q_WRITE_END)
        progress = 1.0
        zoom = 1.0 + SETTLE_PULSE * math.sin(math.pi * u)
        sweep = u
    return dict(q=q, zoom=zoom, progress=progress, sweep=sweep)


if __name__ == '__main__':
    for q in (0.0, 0.02, 0.05, 0.1, 0.3, 0.5, 0.8, 0.93, 0.97, 1.0):
        s = state_at(q)
        print('q=%.2f zoom=%.3f p=%.3f sweep=%.2f' % (q, s['zoom'], s['progress'], s['sweep']))
