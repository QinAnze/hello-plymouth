#!/usr/bin/env python3
"""Minimal headless OpenGL ES 3 renderer built on ctypes (EGL + libGLESv2).

No third-party Python packages beyond numpy are required; the GL work is done
by the system's Mesa/EGL stack (GPU where available, llvmpipe otherwise).
"""
import ctypes
from ctypes import (POINTER, byref, c_char_p, c_float, c_int, c_size_t, c_uint,
                    c_void_p, create_string_buffer)

import numpy as np

# ---- EGL constants ----
EGL_NONE = 0x3038
EGL_DEFAULT_DISPLAY = c_void_p(0)
EGL_NO_DISPLAY = c_void_p(0)
EGL_NO_SURFACE = c_void_p(0)
EGL_NO_CONTEXT = c_void_p(0)
EGL_OPENGL_ES_API = 0x30A0
EGL_SURFACE_TYPE = 0x3033
EGL_PBUFFER_BIT = 0x0001
EGL_RENDERABLE_TYPE = 0x3040
EGL_OPENGL_ES3_BIT = 0x00000040
EGL_OPENGL_ES2_BIT = 0x0004
EGL_RED_SIZE = 0x3024
EGL_GREEN_SIZE = 0x3023
EGL_BLUE_SIZE = 0x3022
EGL_ALPHA_SIZE = 0x3021
EGL_WIDTH = 0x3057
EGL_HEIGHT = 0x3056
EGL_CONTEXT_CLIENT_VERSION = 0x3098
EGL_PLATFORM_SURFACELESS_MESA = 0x31DD
EGL_PLATFORM_DEVICE_EXT = 0x313F
EGL_EXTENSIONS = 0x3055

# ---- GL constants ----
GL_VERTEX_SHADER = 0x8B31
GL_FRAGMENT_SHADER = 0x8B30
GL_COMPILE_STATUS = 0x8B81
GL_LINK_STATUS = 0x8B82
GL_INFO_LOG_LENGTH = 0x8B84
GL_TEXTURE_2D = 0x0DE1
GL_RGB = 0x1907
GL_RGB8 = 0x8051
GL_RGBA = 0x1908
GL_RGBA8 = 0x8058
GL_UNSIGNED_BYTE = 0x1401
GL_TEXTURE_MIN_FILTER = 0x2801
GL_TEXTURE_MAG_FILTER = 0x2800
GL_TEXTURE_WRAP_S = 0x2802
GL_TEXTURE_WRAP_T = 0x2803
GL_LINEAR = 0x2601
GL_CLAMP_TO_EDGE = 0x812F
GL_TEXTURE0 = 0x84C0
GL_FRAMEBUFFER = 0x8D40
GL_COLOR_ATTACHMENT0 = 0x8CE0
GL_FRAMEBUFFER_COMPLETE = 0x8CD5
GL_TRIANGLES = 0x0004
GL_PACK_ALIGNMENT = 0x0D05
GL_UNPACK_ALIGNMENT = 0x0CF5
GL_MAX_TEXTURE_SIZE = 0x0D33
GL_RENDERER = 0x1F01
GL_VERSION = 0x1F02


class EGLGL:
    def __init__(self):
        self.egl = ctypes.CDLL('libEGL.so.1')
        self.gles = ctypes.CDLL('libGLESv2.so.2')
        self._proc = None
        self.dpy = self.ctx = self.surf = None
        self._init_egl()
        self._init_gl()
        self._progs = []

    # ---------- EGL bootstrap ----------
    def _proc_addr(self, name):
        if self._proc is None:
            f = self.egl.eglGetProcAddress
            f.restype = c_void_p
            f.argtypes = [c_char_p]
            self._proc = f
        return self._proc(name.encode())

    def _api(self, name, restype, argtypes, lib=None):
        lib = lib or self.gles
        fn = getattr(lib, name, None)
        if fn is None:
            addr = self._proc_addr(name)
            if not addr:
                raise RuntimeError('missing GL symbol ' + name)
            fn = ctypes.CFUNCTYPE(restype, *argtypes)(addr)
        else:
            fn.restype = restype
            fn.argtypes = argtypes
        return fn

    def _init_egl(self):
        egl = self.egl
        egl.eglGetProcAddress.restype = c_void_p
        egl.eglGetProcAddress.argtypes = [c_char_p]
        egl.eglInitialize.argtypes = [c_void_p, POINTER(c_int), POINTER(c_int)]
        egl.eglInitialize.restype = c_uint
        egl.eglBindAPI.argtypes = [c_uint]
        egl.eglBindAPI.restype = c_uint
        egl.eglChooseConfig.argtypes = [c_void_p, POINTER(c_int), POINTER(c_void_p), c_int, POINTER(c_int)]
        egl.eglChooseConfig.restype = c_uint
        egl.eglCreatePbufferSurface.argtypes = [c_void_p, c_void_p, POINTER(c_int)]
        egl.eglCreatePbufferSurface.restype = c_void_p
        egl.eglCreateContext.argtypes = [c_void_p, c_void_p, c_void_p, POINTER(c_int)]
        egl.eglCreateContext.restype = c_void_p
        egl.eglMakeCurrent.argtypes = [c_void_p, c_void_p, c_void_p, c_void_p]
        egl.eglMakeCurrent.restype = c_uint
        egl.eglGetError.restype = c_int
        egl.eglGetDisplay.argtypes = [c_void_p]
        egl.eglGetDisplay.restype = c_void_p
        egl.eglQueryString.argtypes = [c_void_p, c_int]
        egl.eglQueryString.restype = c_char_p

        get_platform = None
        for name in ('eglGetPlatformDisplay', 'eglGetPlatformDisplayEXT'):
            addr = egl.eglGetProcAddress(name.encode())
            if addr:
                get_platform = ctypes.CFUNCTYPE(c_void_p, c_uint, c_void_p, c_void_p)(addr)
                break

        candidates = []
        if get_platform:
            candidates.append(lambda: get_platform(EGL_PLATFORM_SURFACELESS_MESA, EGL_DEFAULT_DISPLAY, None))
            candidates.append(lambda: get_platform(EGL_PLATFORM_DEVICE_EXT, c_void_p(0), None))
        candidates.append(lambda: egl.eglGetDisplay(EGL_DEFAULT_DISPLAY))

        last_err = None
        for maker in candidates:
            try:
                dpy = maker()
            except Exception as e:  # noqa: BLE001
                last_err = e
                continue
            if not dpy:
                last_err = 'eglGetPlatformDisplay returned NULL'
                continue
            maj, mnr = c_int(0), c_int(0)
            if not egl.eglInitialize(dpy, byref(maj), byref(mnr)):
                last_err = 'eglInitialize failed (0x%x)' % egl.eglGetError()
                continue
            self.dpy = ctypes.c_void_p(dpy)
            self.egl_major, self.egl_minor = maj.value, mnr.value
            break
        if not self.dpy:
            raise RuntimeError('could not initialise EGL: %s' % last_err)

        egl.eglBindAPI(EGL_OPENGL_ES_API)
        # choose a config
        attrib_sets = [
            [EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT,
             EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_NONE],
            [EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_ES2_BIT,
             EGL_RED_SIZE, 8, EGL_GREEN_SIZE, 8, EGL_BLUE_SIZE, 8, EGL_ALPHA_SIZE, 8, EGL_NONE],
            [EGL_RENDERABLE_TYPE, EGL_OPENGL_ES3_BIT, EGL_NONE],
        ]
        cfg = c_void_p(0)
        n = c_int(0)
        for attrs in attrib_sets:
            arr = (c_int * len(attrs))(*attrs)
            if egl.eglChooseConfig(self.dpy, arr, byref(cfg), 1, byref(n)) and n.value >= 1 and cfg.value:
                break
            cfg = c_void_p(0)
        if not cfg.value:
            raise RuntimeError('eglChooseConfig failed (0x%x)' % egl.eglGetError())

        pattrs = (c_int * 5)(EGL_WIDTH, 1, EGL_HEIGHT, 1, EGL_NONE)
        surf = egl.eglCreatePbufferSurface(self.dpy, cfg, pattrs)
        ctx_attrs = (c_int * 3)(EGL_CONTEXT_CLIENT_VERSION, 3, EGL_NONE)
        ctx = egl.eglCreateContext(self.dpy, cfg, EGL_NO_CONTEXT, ctx_attrs)
        if not ctx:
            # try ES2 bit context
            ctx_attrs = (c_int * 3)(EGL_CONTEXT_CLIENT_VERSION, 2, EGL_NONE)
            ctx = egl.eglCreateContext(self.dpy, cfg, EGL_NO_CONTEXT, ctx_attrs)
        if not ctx:
            raise RuntimeError('eglCreateContext failed (0x%x)' % egl.eglGetError())
        if not egl.eglMakeCurrent(self.dpy, surf, surf, ctx):
            raise RuntimeError('eglMakeCurrent failed (0x%x)' % egl.eglGetError())
        self.ctx = ctypes.c_void_p(ctx)
        self.surf = ctypes.c_void_p(surf)

    # ---------- GL function table ----------
    def _init_gl(self):
        P = c_void_p
        I = c_int
        U = c_uint
        self.glCreateShader = self._api('glCreateShader', U, [U])
        self.glShaderSource = self._api('glShaderSource', None, [U, I, POINTER(c_char_p), POINTER(I)])
        self.glCompileShader = self._api('glCompileShader', None, [U])
        self.glGetShaderiv = self._api('glGetShaderiv', None, [U, U, POINTER(I)])
        self.glGetShaderInfoLog = self._api('glGetShaderInfoLog', None, [U, I, POINTER(I), c_void_p])
        self.glCreateProgram = self._api('glCreateProgram', U, [])
        self.glAttachShader = self._api('glAttachShader', None, [U, U])
        self.glLinkProgram = self._api('glLinkProgram', None, [U])
        self.glGetProgramiv = self._api('glGetProgramiv', None, [U, U, POINTER(I)])
        self.glGetProgramInfoLog = self._api('glGetProgramInfoLog', None, [U, I, POINTER(I), c_void_p])
        self.glUseProgram = self._api('glUseProgram', None, [U])
        self.glGetUniformLocation = self._api('glGetUniformLocation', I, [U, c_char_p])
        self.glUniform1f = self._api('glUniform1f', None, [I, c_float])
        self.glUniform1i = self._api('glUniform1i', None, [I, I])
        self.glUniform2f = self._api('glUniform2f', None, [I, c_float, c_float])
        self.glUniform3f = self._api('glUniform3f', None, [I, c_float, c_float, c_float])
        self.glGenTextures = self._api('glGenTextures', None, [I, POINTER(U)])
        self.glBindTexture = self._api('glBindTexture', None, [U, U])
        self.glTexParameteri = self._api('glTexParameteri', None, [U, U, I])
        self.glTexImage2D = self._api('glTexImage2D', None, [U, I, I, I, I, I, U, U, P])
        self.glActiveTexture = self._api('glActiveTexture', None, [U])
        self.glGenFramebuffers = self._api('glGenFramebuffers', None, [I, POINTER(U)])
        self.glBindFramebuffer = self._api('glBindFramebuffer', None, [U, U])
        self.glFramebufferTexture2D = self._api('glFramebufferTexture2D', None, [U, U, U, U, I])
        self.glCheckFramebufferStatus = self._api('glCheckFramebufferStatus', U, [U])
        self.glViewport = self._api('glViewport', None, [I, I, I, I])
        self.glDrawArrays = self._api('glDrawArrays', None, [U, I, I])
        self.glReadPixels = self._api('glReadPixels', None, [I, I, I, I, U, U, P])
        self.glPixelStorei = self._api('glPixelStorei', None, [U, I])
        self.glGenVertexArrays = self._api('glGenVertexArrays', None, [I, POINTER(U)])
        self.glBindVertexArray = self._api('glBindVertexArray', None, [U])
        self.glGetString = self._api('glGetString', c_char_p, [U])
        self.glGetIntegerv = self._api('glGetIntegerv', None, [U, POINTER(I)])

        self.vao = U(0)
        self.glGenVertexArrays(1, byref(self.vao))
        self.glBindVertexArray(self.vao)
        self.glPixelStorei(GL_UNPACK_ALIGNMENT, 1)
        self.glPixelStorei(GL_PACK_ALIGNMENT, 1)

    def info(self):
        r = self.glGetString(GL_RENDERER)
        v = self.glGetString(GL_VERSION)
        return (r.decode() if r else '?'), (v.decode() if v else '?')

    # ---------- shaders ----------
    def _compile(self, kind, src):
        sh = self.glCreateShader(kind)
        b = c_char_p(src.encode())
        self.glShaderSource(sh, 1, byref(b), None)
        self.glCompileShader(sh)
        ok = c_int(0)
        self.glGetShaderiv(sh, GL_COMPILE_STATUS, byref(ok))
        if not ok.value:
            ln = c_int(0)
            self.glGetShaderiv(sh, GL_INFO_LOG_LENGTH, byref(ln))
            buf = create_string_buffer(max(1, ln.value))
            self.glGetShaderInfoLog(sh, len(buf), None, buf)
            raise RuntimeError('shader compile failed: ' + buf.value.decode(errors='replace'))
        return sh

    def build_program(self, vert_src, frag_src):
        vs = self._compile(GL_VERTEX_SHADER, vert_src)
        fs = self._compile(GL_FRAGMENT_SHADER, frag_src)
        prog = self.glCreateProgram()
        self.glAttachShader(prog, vs)
        self.glAttachShader(prog, fs)
        self.glLinkProgram(prog)
        ok = c_int(0)
        self.glGetProgramiv(prog, GL_LINK_STATUS, byref(ok))
        if not ok.value:
            ln = c_int(0)
            self.glGetProgramiv(prog, GL_INFO_LOG_LENGTH, byref(ln))
            buf = create_string_buffer(max(1, ln.value))
            self.glGetProgramInfoLog(prog, len(buf), None, buf)
            raise RuntimeError('program link failed: ' + buf.value.decode(errors='replace'))
        self._progs.append(prog)
        return prog

    def uniform(self, prog, name):
        return self.glGetUniformLocation(prog, name.encode())

    # ---------- textures & fbo ----------
    def texture_rgb(self, arr):
        """arr: uint8 (H, W, 3) top-down -> GL texture (flip to bottom-up)."""
        h, w = arr.shape[:2]
        data = np.ascontiguousarray(arr[::-1])
        tex = c_uint(0)
        self.glGenTextures(1, byref(tex))
        self.glBindTexture(GL_TEXTURE_2D, tex.value)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_S, GL_CLAMP_TO_EDGE)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_WRAP_T, GL_CLAMP_TO_EDGE)
        self.glTexImage2D(GL_TEXTURE_2D, 0, GL_RGB8, w, h, 0, GL_RGB, GL_UNSIGNED_BYTE,
                          data.ctypes.data_as(c_void_p))
        return tex.value

    def make_target(self, w, h):
        tex = c_uint(0)
        self.glGenTextures(1, byref(tex))
        self.glBindTexture(GL_TEXTURE_2D, tex.value)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_LINEAR)
        self.glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_LINEAR)
        self.glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, None)
        fbo = c_uint(0)
        self.glGenFramebuffers(1, byref(fbo))
        self.glBindFramebuffer(GL_FRAMEBUFFER, fbo.value)
        self.glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, tex.value, 0)
        status = self.glCheckFramebufferStatus(GL_FRAMEBUFFER)
        if status != GL_FRAMEBUFFER_COMPLETE:
            raise RuntimeError('framebuffer incomplete: 0x%x' % status)
        self.glViewport(0, 0, w, h)
        return tex.value, fbo.value

    def render_to_rgba(self, fbo, w, h):
        """Read the currently bound fbo; returns uint8 (H, W, 4) top-down array."""
        buf = np.empty((h, w, 4), dtype=np.uint8)
        self.glBindFramebuffer(GL_FRAMEBUFFER, fbo)
        self.glReadPixels(0, 0, w, h, GL_RGBA, GL_UNSIGNED_BYTE, buf.ctypes.data_as(c_void_p))
        return buf[::-1].copy()

    def draw_fullscreen(self):
        self.glDrawArrays(GL_TRIANGLES, 0, 3)
