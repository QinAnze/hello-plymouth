#!/usr/bin/env python3
"""Local web GUI for the hello-plymouth deployment tool (Python stdlib only).

Run via install.sh, or directly:
    python3 gui/server.py [--port 8737] [--no-browser]

The page lets the user pick a background wallpaper (upload or built-in),
choose whether to derive the glass tint from the wallpaper (matugen, falling
back to a built-in extractor), preview the composited splash and deploy it to
Plymouth with one click (root via pkexec).
"""
import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import traceback
import urllib.parse
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = os.path.normpath(os.path.join(os.path.dirname(os.path.abspath(__file__)), '..'))
sys.path.insert(0, os.path.join(ROOT, 'renderer'))
sys.path.insert(0, os.path.join(ROOT, 'deploy'))

import build_theme  # noqa: E402
import palette as palette_mod  # noqa: E402
import render_frames as rf  # noqa: E402
from PIL import Image  # noqa: E402

GUI_DIR = os.path.join(ROOT, 'build', 'gui')
STATE_FILE = os.path.join(GUI_DIR, 'state.json')
STAGING_DIR = os.path.join(ROOT, 'build', 'staging')
DEFAULT_WALLPAPER = os.path.join(ROOT, 'assets', 'wallpaper_default.jpg')
STATIC_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), 'static')

_job_lock = threading.Lock()
_job = {'running': False, 'done': False, 'ok': False, 'log': [], 'started': 0.0, 'elapsed': 0.0}
_preview_lock = threading.Lock()
_preview_cache = {'key': None, 'palette': None, 'note': '', 'images': []}


def load_state():
    st = {'source': 'default', 'wallpaper_path': DEFAULT_WALLPAPER, 'wallpaper_name': '内置示例壁纸',
          'extract_color': False, 'size_pct': 55.0, 'sound': False}
    try:
        with open(STATE_FILE) as f:
            saved = json.load(f)
        if saved.get('source') == 'upload' and not os.path.exists(saved.get('wallpaper_path', '')):
            saved['source'] = 'default'
            saved['wallpaper_path'] = DEFAULT_WALLPAPER
            saved['wallpaper_name'] = '内置示例壁纸'
        st.update(saved)
    except Exception:  # noqa: BLE001
        pass
    if not os.path.exists(st.get('wallpaper_path', '')):
        st['wallpaper_path'] = DEFAULT_WALLPAPER
        st['source'] = 'default'
    try:
        st['size_pct'] = max(30.0, min(80.0, float(st.get('size_pct', 55.0))))
    except Exception:  # noqa: BLE001
        st['size_pct'] = 55.0
    st['sound'] = bool(st.get('sound', False))
    return st


def save_state(st):
    os.makedirs(GUI_DIR, exist_ok=True)
    with open(STATE_FILE, 'w') as f:
        json.dump(st, f, indent=2)


def current_plymouth_theme():
    """Cross-distro guess at the current default Plymouth theme name."""
    for link in ('/etc/alternatives/default.plymouth',
                 '/usr/share/plymouth/themes/default.plymouth'):
        try:
            if os.path.islink(link) or os.path.exists(link):
                name = os.path.basename(os.path.realpath(link))
                if name.endswith('.plymouth'):
                    name = name[:-len('.plymouth')]
                if name and name != 'default':
                    return name
        except Exception:  # noqa: BLE001
            pass
    try:
        with open('/etc/plymouth/plymouthd.conf') as f:
            for line in f:
                line = line.strip()
                if line.startswith('Theme'):
                    val = line.split('=', 1)[1].strip()
                    if val:
                        return val
    except Exception:  # noqa: BLE001
        pass
    return ''


def env_info():
    st = load_state()
    try:
        sw, sh, sname = build_theme.detect_screen()
    except Exception:  # noqa: BLE001
        sw, sh, sname = 1920, 1080, 'fallback'
    cur = current_plymouth_theme()
    return {
        'state': st,
        'matugen': palette_mod.matugen_available(),
        'aplay': shutil.which('aplay') is not None,
        'screen': {'w': sw, 'h': sh, 'name': sname},
        'plugin_built': os.path.exists(os.path.join(ROOT, 'build', 'hello-plymouth.so')),
        'current_theme': cur,
        'frames': 121,
        'default_palette': palette_mod.DEFAULT_PALETTE,
        'test_root': os.environ.get('HELLO_PLYMOUTH_ROOT', ''),
        'is_root': os.geteuid() == 0,
    }


def resolve_preview_palette(st):
    wp = st['wallpaper_path']
    if st.get('extract_color'):
        try:
            return palette_mod.palette_from_matugen(wp), 'matugen'
        except Exception as e:  # noqa: BLE001
            p = palette_mod.palette_from_builtin(wp)
            return p, 'builtin (matugen 不可用: %s)' % str(e)[:80]
    return dict(palette_mod.DEFAULT_PALETTE), 'default'


def make_previews(st):
    os.makedirs(GUI_DIR, exist_ok=True)
    pal, note = resolve_preview_palette(st)
    sw, sh, _ = build_theme.detect_screen()
    size_pct = float(st.get('size_pct', 55.0))
    key = (st['wallpaper_path'], bool(st.get('extract_color')), size_pct, sw, sh,
           json.dumps(pal, sort_keys=True))
    with _preview_lock:
        if _preview_cache['key'] == key:
            return {'palette': _preview_cache['palette'], 'note': _preview_cache['note'],
                    'images': _preview_cache['images']}
    images = []
    for q, tag in ((0.58, 'mid'), (1.0, 'final')):
        img = rf.composite_mock(lambda w, h: rf.FrameRenderer(w, h), q, pal,
                                st['wallpaper_path'], sw, sh, mock_w=960, size_pct=size_pct)
        name = 'preview_%s.png' % tag
        img.save(os.path.join(GUI_DIR, name))
        images.append({'tag': tag, 'q': q, 'url': '/preview/%s?ts=%d' % (name, int(time.time() * 1000))})
    out = {'palette': pal, 'note': note, 'images': images}
    with _preview_lock:
        _preview_cache.update({'key': key, 'palette': pal, 'note': note, 'images': images})
    return out


def run_deploy():
    logs = _job['log']
    try:
        st = load_state()
        log = lambda msg: (logs.append(str(msg)), None)[1]
        log('palette mode: %s' % ('extract from wallpaper' if st.get('extract_color') else 'default ice-blue'))
        if os.path.isdir(STAGING_DIR):
            shutil.rmtree(STAGING_DIR)
        os.makedirs(STAGING_DIR, exist_ok=True)
        meta = build_theme.build_theme(
            st['wallpaper_path'], STAGING_DIR,
            extract_color=bool(st.get('extract_color')), log=log,
            size_pct=float(st.get('size_pct', 55.0)))
        log('palette resolved: %s (%s)' % (meta['palette']['name'], meta['palette']['source']))

        # optional boot chime: stage wav + helper script + systemd unit
        for f in ('boot-chime.wav', 'boot-chime.sh', 'boot-chime.service'):
            fp = os.path.join(STAGING_DIR, f)
            if os.path.exists(fp):
                os.remove(fp)
        if st.get('sound'):
            wav_src = os.path.join(ROOT, 'assets', 'mac-cut.wav')
            if not os.path.exists(wav_src):
                log('warning: assets/mac-cut.wav missing - boot chime skipped')
            else:
                shutil.copy2(wav_src, os.path.join(STAGING_DIR, 'boot-chime.wav'))
                shutil.copy2(os.path.join(ROOT, 'deploy', 'boot-chime.sh'),
                             os.path.join(STAGING_DIR, 'boot-chime.sh'))
                shutil.copy2(os.path.join(ROOT, 'deploy', 'boot-chime.service'),
                             os.path.join(STAGING_DIR, 'boot-chime.service'))
                log('boot chime enabled: staged mac-cut.wav + systemd unit')
        else:
            log('boot chime disabled')

        script = os.path.join(ROOT, 'deploy', 'install_root.sh')
        test_root = os.environ.get('HELLO_PLYMOUTH_ROOT', '')
        if test_root:
            cmd = [script, STAGING_DIR, '--root', test_root]
            log('[test mode] installing into fake root: %s' % test_root)
        elif os.geteuid() == 0:
            cmd = [script, STAGING_DIR]
        elif shutil.which('pkexec'):
            cmd = ['pkexec', script, STAGING_DIR]
        else:
            log('ERROR: pkexec not found and not running as root; cannot install system files')
            _job['ok'] = False
            return

        p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                             bufsize=1)
        for line in p.stdout:
            log(line.rstrip())
        rc = p.wait()
        if rc != 0:
            log('ERROR: install step failed with exit code %d' % rc)
            _job['ok'] = False
            return
        log('DONE: hello-plymouth deployed. Reboot to see it (Plymouth runs before the desktop).')
        _job['ok'] = True
    except Exception:  # noqa: BLE001
        logs.append(traceback.format_exc())
        _job['ok'] = False
    finally:
        _job['running'] = False
        _job['done'] = True
        _job['elapsed'] = time.time() - _job['started']


class Handler(BaseHTTPRequestHandler):
    server_version = 'HelloPlymouthGUI/1.0'

    def log_message(self, fmt, *args):  # quiet
        pass

    def _send(self, code, body, ctype='application/json; charset=utf-8'):
        if isinstance(body, (dict, list)):
            body = json.dumps(body).encode()
        elif isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()
        self.wfile.write(body)

    def _read_body(self):
        n = int(self.headers.get('Content-Length', '0') or 0)
        return self.rfile.read(n) if n > 0 else b''

    def do_GET(self):
        u = urllib.parse.urlparse(self.path)
        path = u.path
        qs = urllib.parse.parse_qs(u.query)
        try:
            if path == '/' or path == '/index.html':
                return self._serve_file(os.path.join(STATIC_DIR, 'index.html'), 'text/html; charset=utf-8')
            if path.startswith('/static/'):
                rel = os.path.normpath(path[len('/static/'):])
                if rel.startswith('..'):
                    return self._send(403, {'error': 'forbidden'})
                return self._serve_file(os.path.join(STATIC_DIR, rel))
            if path == '/api/state':
                return self._send(200, env_info())
            if path == '/wallpaper-thumb':
                st = load_state()
                try:
                    im = Image.open(st['wallpaper_path']).convert('RGB')
                    iw, ih = im.size
                    tw, th = 396, 246
                    sc = max(tw / iw, th / ih)
                    nw, nh = int(iw * sc + 0.5), int(ih * sc + 0.5)
                    im = im.resize((nw, nh), Image.LANCZOS)
                    l, t = (nw - tw) // 2, (nh - th) // 2
                    im = im.crop((l, t, l + tw, t + th))
                    import io
                    buf = io.BytesIO()
                    im.save(buf, 'JPEG', quality=85)
                    return self._send(200, buf.getvalue(), 'image/jpeg')
                except Exception:  # noqa: BLE001
                    return self._send(404, {'error': 'no wallpaper'})
            if path == '/api/preview':
                return self._send(200, make_previews(load_state()))
            if path.startswith('/preview/'):
                rel = os.path.basename(path[len('/preview/'):])
                return self._serve_file(os.path.join(GUI_DIR, rel))
            if path.startswith('/uploads/'):
                rel = os.path.basename(path[len('/uploads/'):])
                return self._serve_file(os.path.join(GUI_DIR, rel))
            if path == '/api/job':
                with _job_lock:
                    return self._send(200, dict(_job))
            return self._send(404, {'error': 'not found'})
        except Exception:  # noqa: BLE001
            return self._send(500, {'error': traceback.format_exc()})

    def do_POST(self):
        u = urllib.parse.urlparse(self.path)
        path = u.path
        qs = urllib.parse.parse_qs(u.query)
        try:
            if path == '/api/wallpaper':
                data = self._read_body()
                name = (qs.get('name') or ['wallpaper'])[0]
                ext = os.path.splitext(name)[1].lower()
                if ext not in ('.jpg', '.jpeg', '.png', '.webp', '.bmp'):
                    ext = '.img'
                os.makedirs(GUI_DIR, exist_ok=True)
                tmp = os.path.join(GUI_DIR, 'wallpaper_upload' + ext)
                with open(tmp, 'wb') as f:
                    f.write(data)
                try:
                    im = Image.open(tmp)
                    im.verify()
                    im = Image.open(tmp).convert('RGB')
                    # normalise to a clean file we can read later
                    norm = os.path.join(GUI_DIR, 'wallpaper_custom.png')
                    im.save(norm)
                    os.remove(tmp)
                except Exception as e:  # noqa: BLE001
                    raise RuntimeError('无法识别的图片: %s' % e)
                st = load_state()
                st.update({'source': 'upload', 'wallpaper_path': norm,
                           'wallpaper_name': name or '自定义壁纸'})
                save_state(st)
                return self._send(200, {'ok': True, 'state': st})
            if path == '/api/config':
                body = json.loads(self._read_body().decode() or '{}')
                st = load_state()
                if 'source' in body:
                    if body['source'] == 'default':
                        st['source'] = 'default'
                        st['wallpaper_path'] = DEFAULT_WALLPAPER
                        st['wallpaper_name'] = '内置示例壁纸'
                    elif body['source'] == 'path' and body.get('path'):
                        p = os.path.expanduser(body['path'])
                        if not os.path.exists(p):
                            return self._send(400, {'error': '文件不存在'})
                        try:
                            Image.open(p).verify()
                        except Exception:  # noqa: BLE001
                            return self._send(400, {'error': '无法读取图片'})
                        st['source'] = 'path'
                        st['wallpaper_path'] = p
                        st['wallpaper_name'] = os.path.basename(p)
                if 'extract_color' in body:
                    st['extract_color'] = bool(body['extract_color'])
                if 'size_pct' in body:
                    try:
                        st['size_pct'] = max(30.0, min(80.0, float(body['size_pct'])))
                    except Exception:  # noqa: BLE001
                        pass
                if 'sound' in body:
                    st['sound'] = bool(body['sound'])
                save_state(st)
                return self._send(200, {'ok': True, 'state': st})
            if path == '/api/deploy':
                with _job_lock:
                    if _job['running']:
                        return self._send(409, {'error': 'deployment already running'})
                    _job.update({'running': True, 'done': False, 'ok': False, 'log': [],
                                 'started': time.time(), 'elapsed': 0.0})
                t = threading.Thread(target=run_deploy, daemon=True)
                t.start()
                return self._send(200, {'started': True})
            return self._send(404, {'error': 'not found'})
        except Exception as e:  # noqa: BLE001
            return self._send(500, {'error': str(e)})

    def _serve_file(self, full, ctype=None):
        if not os.path.isfile(full):
            return self._send(404, {'error': 'not found'})
        if ctype is None:
            ext = os.path.splitext(full)[1].lower()
            ctype = {'.html': 'text/html; charset=utf-8', '.js': 'application/javascript; charset=utf-8',
                     '.css': 'text/css; charset=utf-8', '.png': 'image/png',
                     '.jpg': 'image/jpeg', '.svg': 'image/svg+xml'}.get(ext, 'application/octet-stream')
        with open(full, 'rb') as f:
            data = f.read()
        self._send(200, data, ctype)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8737)
    ap.add_argument('--host', default='127.0.0.1')
    ap.add_argument('--no-browser', action='store_true')
    a = ap.parse_args()
    os.makedirs(GUI_DIR, exist_ok=True)
    srv = ThreadingHTTPServer((a.host, a.port), Handler)
    url = 'http://%s:%d/' % (a.host, a.port)
    print('hello-plymouth GUI:', url, flush=True)
    if not a.no_browser:
        try:
            webbrowser.open(url)
        except Exception:  # noqa: BLE001
            pass
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print('\nbye')


if __name__ == '__main__':
    main()
