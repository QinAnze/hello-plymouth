#!/usr/bin/env python3
"""Glass colour palettes: default ice blue, matugen-derived, builtin fallback."""
import colorsys
import json
import os
import re
import shutil
import subprocess

DEFAULT_PALETTE = {
    'name': 'ice-blue',
    'source': 'default',
    'tint': [0.46, 0.67, 1.00],
    'tint_deep': [0.22, 0.44, 0.96],
    'tint_light': [0.92, 0.97, 1.00],
}


def _clamp01(x):
    return 0.0 if x < 0.0 else 1.0 if x > 1.0 else x


def hex_to_rgb(h):
    h = h.strip().lstrip('#')
    if len(h) == 8:
        h = h[:6]
    if len(h) != 6:
        raise ValueError('bad colour: %r' % h)
    return [int(h[0:2], 16) / 255.0, int(h[2:4], 16) / 255.0, int(h[4:6], 16) / 255.0]


def rgb_to_hex(c):
    return '#%02x%02x%02x' % tuple(max(0, min(255, round(v * 255))) for v in c)


def mix(a, b, t):
    return [a[i] * (1 - t) + b[i] * t for i in range(3)]


def adjust_hsv(c, dh=0.0, ds=1.0, dv=1.0):
    h, s, v = colorsys.rgb_to_hsv(*c)
    h = (h + dh) % 1.0
    s = _clamp01(s * ds)
    v = _clamp01(v * dv)
    return list(colorsys.hsv_to_rgb(h, s, v))


def palette_from_base(base, name='custom', source='custom'):
    """Build a coherent 3-colour glass palette from one base tint colour."""
    base = [max(0.05, min(0.95, c)) for c in base]
    deep = adjust_hsv(base, dh=-0.015, ds=1.15, dv=0.72)
    light = mix(adjust_hsv(base, ds=0.55, dv=1.0), [1.0, 1.0, 1.0], 0.62)
    # keep the body bright enough to read as milky glass
    light = [min(1.0, c * 0.96 + 0.08) for c in light]
    return {'name': name, 'source': source, 'tint': base, 'tint_deep': deep, 'tint_light': light}


def _find_keys(obj, wanted):
    """Recursively collect colour strings for wanted keys in matugen json."""
    found = {}

    def walk(o):
        if isinstance(o, dict):
            for k, v in o.items():
                if isinstance(v, str) and v.startswith('#') and k in wanted and k not in found:
                    found[k] = v
                else:
                    walk(v)
        elif isinstance(o, list):
            for v in o:
                walk(v)

    walk(obj)
    return found


def matugen_available():
    return shutil.which('matugen') is not None


def palette_from_matugen(image_path, mode='dark'):
    """Run matugen on the wallpaper and derive a glass palette from its scheme.

    Returns (palette, info) or raises RuntimeError when matugen is missing/fails.
    """
    exe = shutil.which('matugen')
    if not exe:
        raise RuntimeError('matugen not found in PATH')
    attempts = [
        [exe, 'image', image_path, '-m', mode, '--json'],
        [exe, 'image', image_path, '--mode', mode, '--json'],
        [exe, 'image', image_path, '-m', mode],
    ]
    last_err = ''
    data = None
    for cmd in attempts:
        try:
            r = subprocess.run(cmd, capture_output=True, text=True, timeout=25)
        except Exception as e:  # noqa: BLE001
            last_err = str(e)
            continue
        out = (r.stdout or '').strip()
        if r.returncode == 0 and out:
            m = re.search(r'\{.*\}', out, re.S)
            if m:
                try:
                    data = json.loads(m.group(0))
                    break
                except Exception as e:  # noqa: BLE001
                    last_err = 'json parse: %s' % e
            last_err = 'no json in matugen output'
        else:
            last_err = (r.stderr or out or 'exit %d' % r.returncode).strip()[:200]
    if data is None:
        raise RuntimeError('matugen failed: %s' % last_err)

    cols = _find_keys(data, {'primary', 'primaryContainer', 'primary_container',
                             'secondary', 'tertiary', 'surfaceTint', 'surface_tint'})
    prim = cols.get('primary') or cols.get('secondary') or cols.get('tertiary')
    if not prim:
        raise RuntimeError('matugen json has no primary colour: keys=%s' % list(cols))
    base = hex_to_rgb(prim)
    # matugen dark-scheme primary is a pastel tone; nudge it into glass-suitable range
    h, s, v = colorsys.rgb_to_hsv(*base)
    s = max(s, 0.35)
    v = max(v, 0.72)
    base = list(colorsys.hsv_to_rgb(h, s, v))
    return palette_from_base(base, name='matugen', source='matugen')


def palette_from_builtin(image_path):
    """Fallback colour extraction without matugen: quantised dominant accent."""
    from PIL import Image

    im = Image.open(image_path).convert('RGB')
    im.thumbnail((160, 160))
    q = im.quantize(colors=8, method=Image.Quantize.MEDIANCUT)
    pal = q.getpalette()[:24]
    counts = sorted(q.getcolors(), reverse=True)
    best = None
    best_score = -1.0
    total = sum(c for c, _ in counts)
    for cnt, idx in counts:
        r, g, b = pal[idx * 3:idx * 3 + 3]
        h, s, v = colorsys.rgb_to_hsv(r / 255.0, g / 255.0, b / 255.0)
        # prefer saturated mid-bright colours (vibrant accent)
        score = (s * 0.65 + 0.35) * (0.35 + 0.65 * (1.0 - abs(v - 0.62) * 1.8)) * ((cnt + total * 0.02) / total) ** 0.25
        if 0.05 < v < 0.97 and score > best_score:
            best_score = score
            best = (r / 255.0, g / 255.0, b / 255.0)
    if best is None:
        best = (0.50, 0.69, 1.00)
    base = list(colorsys.hsv_to_rgb(colorsys.rgb_to_hsv(*best)[0],
                                    max(0.42, colorsys.rgb_to_hsv(*best)[1]),
                                    0.88))
    return palette_from_base(base, name='builtin', source='builtin')


def resolve_palette(image_path=None, use_extract=False):
    """High level helper used by the GUI/deploy scripts."""
    if not use_extract or not image_path or not os.path.exists(image_path):
        return dict(DEFAULT_PALETTE)
    try:
        return palette_from_matugen(image_path)
    except Exception:  # noqa: BLE001
        return palette_from_builtin(image_path)


if __name__ == '__main__':
    print(json.dumps(DEFAULT_PALETTE, indent=2))
    print(json.dumps(palette_from_builtin(
        os.path.join(os.path.dirname(__file__), '..', 'assets', 'wallpaper_default.jpg')), indent=2))
