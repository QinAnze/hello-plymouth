#!/usr/bin/env python3
"""Compact frame container shared between the Python baker and the C plugin.

Format v2 ("HLGP0002", sparse delta frames -- fast to decode and small):

    char   magic[8]        = "HLGP0002"
    uint32 frame_width     (canvas overlay pixels)
    uint32 frame_height
    uint32 frame_count
    uint32 screen_width    (design screen the frames were laid out for)
    uint32 screen_height
    uint32 flags           (bit0: premultiplied ARGB8888 little-endian)
    uint32 keyframe_every  (every Nth frame also has a full keyframe; 0 is frame 0)
    uint32 frame_size[frame_count]         (payload for every frame)
    uint32 keyframe_size[keyframe_count]   (full frames for indices K, 2K, ...)
    <frame payloads>
    <keyframe payloads>

Frame payload 0 is a full keyframe; every other frame payload is a sparse delta
against the previous frame, so sequential playback only ever applies tiny
deltas and never decodes a full frame.  Keyframes (stored separately at the end
of the file) are only used for random seeks / big progress jumps.
Payload = 1 type byte + zlib stream:
    type 0 = full frame (frame_w * frame_h uint32 ARGB)
    type 1 = delta: u32 run_count then per run:
             u32 start_pixel, u32 pixel_count, pixel_count*u32 ARGB

The legacy v1 ("HLGP0001", full zlib frames) is still readable by the plugin.
"""
import struct
import zlib

import numpy as np

MAGIC_V1 = b'HLGP0001'
MAGIC_V2 = b'HLGP0002'
HEADER_V1_FMT = '<8sIIIIII'
HEADER_V1_SIZE = struct.calcsize(HEADER_V1_FMT)
HEADER_V2_FMT = '<8sIIIIIII'
HEADER_V2_SIZE = struct.calcsize(HEADER_V2_FMT)
FLAG_PREMULT_ARGB = 1
KEYFRAME_EVERY = 20
RUN_GAP_MERGE = 3          # merge runs separated by <= this many unchanged pixels


def premult_rgba_to_argb_u32(frame_rgba_u8):
    """(H,W,4) premultiplied RGBA uint8 -> (H,W) uint32 ARGB values."""
    a = frame_rgba_u8[..., 3].astype(np.uint32)
    r = np.minimum(frame_rgba_u8[..., 0].astype(np.uint32), a)
    g = np.minimum(frame_rgba_u8[..., 1].astype(np.uint32), a)
    b = np.minimum(frame_rgba_u8[..., 2].astype(np.uint32), a)
    return (a << 24) | (r << 16) | (g << 8) | b


def _encode_delta_payload(prev_flat, cur_flat):
    changed = np.flatnonzero(prev_flat != cur_flat)
    if changed.size == 0:
        return struct.pack('<I', 0)
    diffs = np.diff(changed)
    breaks = np.flatnonzero(diffs > RUN_GAP_MERGE + 1)
    starts = np.concatenate(([0], breaks + 1))
    ends = np.concatenate((breaks, [changed.size - 1]))
    parts = [struct.pack('<I', starts.size)]
    for s, e in zip(starts, ends):
        first = int(changed[s])
        last = int(changed[e])
        length = last - first + 1
        parts.append(struct.pack('<II', first, length))
        parts.append(cur_flat[first:last + 1].astype('<u4').tobytes())
    return b''.join(parts)


def pack_container(out_path, frames_argb, screen_w, screen_h, keyframe_every=KEYFRAME_EVERY,
                   zwindow=None):
    """frames_argb: iterable of uint32 (H,W) ARGB arrays (premultiplied)."""
    frames = [np.ascontiguousarray(f, dtype='<u4') for f in frames_argb]
    count = len(frames)
    h, w = frames[0].shape
    keyframe_every = max(1, int(keyframe_every))
    key_indices = list(range(keyframe_every, count, keyframe_every))

    frame_blobs = []
    prev_flat = None
    for i, f in enumerate(frames):
        flat = f.reshape(-1)
        if i == 0:
            blob = b'\x00' + zlib.compress(flat.tobytes(), 9)
        else:
            blob = b'\x01' + zlib.compress(_encode_delta_payload(prev_flat, flat), 9)
        frame_blobs.append(blob)
        prev_flat = flat
    key_blobs = []
    for i in key_indices:
        key_blobs.append(b'\x00' + zlib.compress(frames[i].reshape(-1).tobytes(), 9))

    fsizes = [len(b) for b in frame_blobs]
    ksizes = [len(b) for b in key_blobs]
    with open(out_path, 'wb') as fp:
        fp.write(struct.pack(HEADER_V2_FMT, MAGIC_V2, w, h, count, screen_w, screen_h,
                             FLAG_PREMULT_ARGB, keyframe_every))
        fp.write(struct.pack('<%dI' % count, *fsizes))
        if ksizes:
            fp.write(struct.pack('<%dI' % len(ksizes), *ksizes))
        for b in frame_blobs:
            fp.write(b)
        for b in key_blobs:
            fp.write(b)
    total = HEADER_V2_SIZE + 4 * count + 4 * len(ksizes) + sum(fsizes) + sum(ksizes)
    return {'path': out_path, 'width': w, 'height': h, 'count': count,
            'bytes': total, 'raw_bytes': w * h * 4 * count,
            'keyframe_every': keyframe_every}


def read_header(path):
    with open(path, 'rb') as fp:
        magic = fp.read(8)
        if magic == MAGIC_V2:
            rest = fp.read(HEADER_V2_SIZE - 8)
            _, w, h, count, sw, sh, flags, keyframe_every = struct.unpack(HEADER_V2_FMT, magic + rest)
            keyframe_every = max(1, int(keyframe_every))
            ver = 2
        elif magic == MAGIC_V1:
            rest = fp.read(HEADER_V1_SIZE - 8)
            _, w, h, count, sw, sh, flags = struct.unpack(HEADER_V1_FMT, magic + rest)
            keyframe_every = 1
            ver = 1
        else:
            raise ValueError('bad container magic %r' % magic)
        sizes = struct.unpack('<%dI' % count, fp.read(4 * count))
        key_indices = list(range(keyframe_every, count, keyframe_every)) if ver == 2 else []
        ksizes = []
        if ver == 2 and key_indices:
            ksizes = list(struct.unpack('<%dI' % len(key_indices), fp.read(4 * len(key_indices))))
        pos = (HEADER_V2_SIZE if ver == 2 else HEADER_V1_SIZE) + 4 * count + 4 * len(ksizes)
        offsets = []
        for s in sizes:
            offsets.append((pos, s))
            pos += s
        key_offsets = []
        for s in ksizes:
            key_offsets.append((pos, s))
            pos += s
    return {'path': path, 'version': ver, 'magic': magic.decode('ascii', 'replace'),
            'width': w, 'height': h, 'count': count, 'screen_w': sw, 'screen_h': sh,
            'flags': flags, 'keyframe_every': keyframe_every, 'sizes': sizes,
            'offsets': offsets, 'key_indices': key_indices, 'key_offsets': key_offsets}


def _argb_to_rgba(arr):
    a = (arr >> 24) & 0xFF
    r = (arr >> 16) & 0xFF
    g = (arr >> 8) & 0xFF
    b = arr & 0xFF
    return np.dstack([r, g, b, a]).astype(np.uint8)


def load_frame(path, index, hdr=None):
    """Read & decode one frame -> (H,W,4) premultiplied RGBA uint8 (for tests/previews)."""
    hdr = hdr or read_header(path)
    fpath = hdr['path']
    w, h, count = hdr['width'], hdr['height'], hdr['count']
    if index < 0 or index >= count:
        raise IndexError(index)

    def read_at(off_size):
        off, size = off_size
        with open(fpath, 'rb') as fp:
            fp.seek(off)
            return fp.read(size)

    def decode_full_frame(i):
        if hdr['version'] == 1:
            raw = read_at(hdr['offsets'][i])
            return np.frombuffer(zlib.decompress(raw), dtype='<u4').reshape(h, w).copy()
        k = hdr['keyframe_every']
        if i == 0:
            raw = read_at(hdr['offsets'][0])
            return np.frombuffer(zlib.decompress(raw[1:]), dtype='<u4').reshape(h, w).copy()
        raw = read_at(hdr['key_offsets'][i // k - 1])
        return np.frombuffer(zlib.decompress(raw[1:]), dtype='<u4').reshape(h, w).copy()

    def apply_delta(arr_flat, i):
        raw = read_at(hdr['offsets'][i])
        assert raw[0] == 1
        blob = zlib.decompress(raw[1:])
        n = struct.unpack_from('<I', blob, 0)[0]
        pos = 4
        for _ in range(n):
            start, length = struct.unpack_from('<II', blob, pos)
            pos += 8
            arr_flat[start:start + length] = np.frombuffer(blob, dtype='<u4', count=length, offset=pos)
            pos += length * 4

    if hdr['version'] == 1:
        return _argb_to_rgba(decode_full_frame(index))
    if index == 0:
        return _argb_to_rgba(decode_full_frame(0))
    k = hdr['keyframe_every']
    base = (index // k) * k
    arr = decode_full_frame(base).reshape(-1)
    for j in range(base + 1, index + 1):
        apply_delta(arr, j)
    return _argb_to_rgba(arr.reshape(h, w))
