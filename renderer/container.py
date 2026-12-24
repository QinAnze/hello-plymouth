#!/usr/bin/env python3
"""Compact frame container shared between the Python baker and the C plugin.

Layout (little endian):
    char   magic[8]      = "HLGP0001"
    uint32 frame_width   (canvas overlay pixels)
    uint32 frame_height
    uint32 frame_count
    uint32 screen_width  (design screen the frames were laid out for)
    uint32 screen_height
    uint32 flags         (bit0: premultiplied ARGB8888 little-endian)
    uint32 comp_size[frame_count]
    <zlib streams of comp_size[i] bytes each>

Each decompressed frame is frame_width * frame_height uint32 values in
top-down row order, ARGB8888 packed as (a<<24)|(r<<16)|(g<<8)|b with
premultiplied rgb.
"""
import struct
import zlib

import numpy as np

MAGIC = b'HLGP0001'
HEADER_FMT = '<8sIIIIII'
HEADER_SIZE = struct.calcsize(HEADER_FMT)
FLAG_PREMULT_ARGB = 1


def premult_rgba_to_argb_u32(frame_rgba_u8):
    """(H,W,4) premultiplied RGBA uint8 -> (H,W) uint32 ARGB values."""
    a = frame_rgba_u8[..., 3].astype(np.uint32)
    r = np.minimum(frame_rgba_u8[..., 0].astype(np.uint32), a)
    g = np.minimum(frame_rgba_u8[..., 1].astype(np.uint32), a)
    b = np.minimum(frame_rgba_u8[..., 2].astype(np.uint32), a)
    return (a << 24) | (r << 16) | (g << 8) | b


def pack_container(out_path, frames_argb, screen_w, screen_h, zwindow=None):
    """frames_argb: iterable of uint32 (H,W) ARGB arrays (premultiplied)."""
    frames_argb = list(frames_argb)
    count = len(frames_argb)
    h, w = frames_argb[0].shape
    blobs = []
    for f in frames_argb:
        raw = np.ascontiguousarray(f, dtype='<u4').tobytes()
        blobs.append(zlib.compress(raw, 9))
    sizes = [len(b) for b in blobs]
    with open(out_path, 'wb') as fp:
        fp.write(struct.pack(HEADER_FMT, MAGIC, w, h, count, screen_w, screen_h, FLAG_PREMULT_ARGB))
        fp.write(struct.pack('<%dI' % count, *sizes))
        for b in blobs:
            fp.write(b)
    return {'path': out_path, 'width': w, 'height': h, 'count': count,
            'bytes': HEADER_SIZE + 4 * count + sum(sizes),
            'raw_bytes': w * h * 4 * count}


def read_header(path):
    with open(path, 'rb') as fp:
        head = fp.read(HEADER_SIZE)
        magic, w, h, count, sw, sh, flags = struct.unpack(HEADER_FMT, head)
        if magic != MAGIC:
            raise ValueError('bad container magic %r' % magic)
        sizes = struct.unpack('<%dI' % count, fp.read(4 * count))
        offsets = []
        pos = HEADER_SIZE + 4 * count
        for s in sizes:
            offsets.append((pos, s))
            pos += s
    return {'width': w, 'height': h, 'count': count, 'screen_w': sw,
            'screen_h': sh, 'flags': flags, 'sizes': sizes, 'offsets': offsets}


def load_frame(path, index):
    """Read & decompress one frame -> (H,W,4) premultiplied RGBA uint8."""
    hdr = read_header(path) if not isinstance(path, dict) else path
    if not isinstance(path, dict):
        fpath = path
    else:
        fpath = path['path']
    off, size = hdr['offsets'][index]
    with open(fpath, 'rb') as fp:
        fp.seek(off)
        raw = zlib.decompress(fp.read(size))
    arr = np.frombuffer(raw, dtype='<u4').reshape(hdr['height'], hdr['width'])
    a = (arr >> 24) & 0xFF
    r = (arr >> 16) & 0xFF
    g = (arr >> 8) & 0xFF
    b = arr & 0xFF
    return np.dstack([r, g, b, a]).astype(np.uint8)
