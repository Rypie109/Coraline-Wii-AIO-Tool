"""Standard Nintendo Wii formats: U8 archives, LZ77 / IMD5 wrappers, IMET banners, TPL textures,
BNS banner sound."""
import struct
import numpy as np
from .audio import dsp_decode, wav_bytes


# ============================================================================ containers

def unwrap(d):
    """Strip IMD5 headers and LZ77 compression."""
    while True:
        if d[:4] == b'IMD5':
            d = d[32:]
        elif d[:4] == b'LZ77' and len(d) > 8 and d[4] == 0x10:
            d = lz77_decompress(d[4:])
        else:
            return d


def lz77_decompress(d):
    """Nintendo LZ77 type 0x10 (header: u8 0x10, u24 little-endian decompressed size)."""
    size = d[1] | (d[2] << 8) | (d[3] << 16)
    out = bytearray()
    i = 4
    while len(out) < size and i < len(d):
        flags = d[i]; i += 1
        for bit in range(8):
            if len(out) >= size or i >= len(d): break
            if flags & (0x80 >> bit):
                b1, b2 = d[i], d[i + 1]; i += 2
                n = (b1 >> 4) + 3
                disp = ((b1 & 0xF) << 8 | b2) + 1
                for _ in range(n):
                    out.append(out[-disp])
            else:
                out.append(d[i]); i += 1
    return bytes(out)


def u8_files(d):
    """[(path, bytes)] of a U8 archive."""
    assert d[:4] == b'\x55\xaa\x38\x2d', d[:4]
    root, hsize, data_off = struct.unpack_from('>III', d, 4)
    nodes = struct.unpack_from('>I', d, root + 8)[0]
    strtab = root + 12 * nodes
    out, stack = [], []
    def name(o):
        e = d.index(b'\0', strtab + o)
        return d[strtab + o:e].decode('latin1')
    path_end = []                                    # (end node index, dir name)
    for i in range(1, nodes):
        while path_end and i >= path_end[-1][0]:
            path_end.pop()
        t_name, off, size = struct.unpack_from('>III', d, root + 12 * i)
        typ, noff = t_name >> 24, t_name & 0xFFFFFF
        nm = name(noff)
        prefix = '/'.join(p for _, p in path_end)
        if typ == 1:
            path_end.append((size, nm))
        else:
            out.append(((prefix + '/' if prefix else '') + nm, d[off:off + size]))
    return out


def imet_banner(d):
    """opening.bnr: (titles by language, U8 archive bytes)."""
    o = d.find(b'IMET')
    langs = ['japanese', 'english', 'german', 'french', 'spanish', 'italian', 'dutch', 'chinese_s', 'chinese_t', 'korean']
    titles = {}
    for i, lg in enumerate(langs):
        raw = d[o + 0x1C + 0x54 * i: o + 0x1C + 0x54 * (i + 1)]
        s = raw.decode('utf-16-be', 'ignore').split('\0\0')[0].replace('\0', ' / ').strip(' /')
        if s: titles[lg] = s
    u8 = d.find(b'\x55\xaa\x38\x2d')
    return titles, d[u8:]


# ============================================================================ TPL

def _rgb5a3(v):
    v = v.astype(np.uint32)
    out = np.empty(v.shape + (4,), np.uint8)
    opaque = (v & 0x8000) != 0
    r5 = ((v >> 10) & 31); g5 = ((v >> 5) & 31); b5 = v & 31
    r4 = ((v >> 8) & 15); g4 = ((v >> 4) & 15); b4 = v & 15; a3 = (v >> 12) & 7
    out[..., 0] = np.where(opaque, (r5 << 3) | (r5 >> 2), r4 * 17)
    out[..., 1] = np.where(opaque, (g5 << 3) | (g5 >> 2), g4 * 17)
    out[..., 2] = np.where(opaque, (b5 << 3) | (b5 >> 2), b4 * 17)
    out[..., 3] = np.where(opaque, 255, (a3 << 5) | (a3 << 2) | (a3 >> 1))
    return out


def _rgb565(v):
    v = v.astype(np.uint32)
    out = np.empty(v.shape + (4,), np.uint8)
    r, g, b = (v >> 11) & 31, (v >> 5) & 63, v & 31
    out[..., 0] = (r << 3) | (r >> 2); out[..., 1] = (g << 2) | (g >> 4); out[..., 2] = (b << 3) | (b >> 2)
    out[..., 3] = 255
    return out


def _ia8(v):
    v = v.astype(np.uint32)
    out = np.empty(v.shape + (4,), np.uint8)
    out[..., 0] = out[..., 1] = out[..., 2] = v & 0xFF
    out[..., 3] = v >> 8
    return out


def _palette(raw, fmt):
    v = np.frombuffer(raw, '>u2')
    return [_ia8, _rgb565, _rgb5a3][fmt](v)


BLOCK = {0: (8, 8, 4), 1: (8, 4, 8), 2: (8, 4, 8), 3: (4, 4, 16), 4: (4, 4, 16), 5: (4, 4, 16), 6: (4, 4, 32),
         8: (8, 8, 4), 9: (8, 4, 8), 10: (4, 4, 16), 14: (8, 8, 4)}


def gx_decode(data, fmt, w, h, pal=None):
    """(h, w, 4) uint8 from GX texture data."""
    bw, bh, bpp = BLOCK[fmt]
    W, H = -(-w // bw) * bw, -(-h // bh) * bh
    nbx, nby = W // bw, H // bh
    size = W * H * bpp // 8
    raw = np.frombuffer(data, np.uint8, size)

    def untile(texels):                              # (nby, nbx, bh, bw, ...) -> (H, W, ...)
        t = texels.reshape((nby, nbx, bh, bw) + texels.shape[1:] if texels.ndim > 1 else (nby, nbx, bh, bw))
        return t.swapaxes(1, 2).reshape((H, W) + t.shape[4:])

    if fmt == 14:                                    # CMPR: 8x8 blocks of four 4x4 DXT1 sub-blocks
        blk = raw.reshape(nby, nbx, 2, 2, 8)
        c0 = blk[..., 0:2].copy().view('>u2')[..., 0]; c1 = blk[..., 2:4].copy().view('>u2')[..., 0]
        p0, p1 = _rgb565(c0).astype(np.int32), _rgb565(c1).astype(np.int32)
        gt = (c0 > c1)[..., None]
        p2 = np.where(gt, (2 * p0 + p1) // 3, (p0 + p1) // 2)
        p3 = np.where(gt, (p0 + 2 * p1) // 3, 0)
        pal4 = np.stack([p0, p1, p2, p3], -2).astype(np.uint8)        # (by, bx, sy, sx, 4 entries, rgba)
        pal4[..., 3, 3] = np.where(gt[..., 0], 255, 0)
        bits = blk[..., 4:8].astype(np.int64)                         # one byte per row
        shifts = np.array([6, 4, 2, 0])
        idx = (bits[..., :, None] >> shifts) & 3                      # (by, bx, sy, sx, row, col)
        S = nby * nbx * 4
        px = pal4.reshape(S, 4, 4)[np.arange(S)[:, None], idx.reshape(S, 16)]   # (S, 16, 4)
        img = px.reshape(nby, nbx, 2, 2, 4, 4, 4).transpose(0, 2, 4, 1, 3, 5, 6).reshape(H, W, 4)
        return np.ascontiguousarray(img[:h, :w])
    if fmt in (0, 8):                                # 4 bits per texel
        n = np.empty(raw.size * 2, np.uint8); n[0::2] = raw >> 4; n[1::2] = raw & 15
        t = untile(n)
        if fmt == 8:
            img = pal[t]
        else:
            i = t * 17; img = np.stack([i, i, i, np.full_like(i, 255)], -1)
    elif fmt in (1, 9):
        t = untile(raw)
        img = pal[t] if fmt == 9 else np.stack([t, t, t, np.full_like(t, 255)], -1)
    elif fmt == 2:
        t = untile(raw)
        i, a = (t & 15) * 17, (t >> 4) * 17
        img = np.stack([i, i, i, a], -1).astype(np.uint8)
    elif fmt in (3, 4, 5, 10):
        t = untile(raw.copy().view('>u2'))
        img = {3: _ia8, 4: _rgb565, 5: _rgb5a3}[fmt](t) if fmt != 10 else pal[t & 0x3FFF]
    elif fmt == 6:                                   # RGBA8: 64-byte blocks, AR pairs then GB pairs
        b = raw.reshape(nby * nbx, 2, 16, 2)
        px = np.stack([b[:, 0, :, 1], b[:, 1, :, 0], b[:, 1, :, 1], b[:, 0, :, 0]], -1)   # R G B A
        img = untile(px.reshape(nby * nbx * 16, 4))
    else:
        raise ValueError(f'GX format {fmt}')
    return np.ascontiguousarray(img[:h, :w]).astype(np.uint8)


FORMAT_NAMES = {0: 'I4', 1: 'I8', 2: 'IA4', 3: 'IA8', 4: 'RGB565', 5: 'RGB5A3', 6: 'RGBA8', 8: 'CI4', 9: 'CI8',
                10: 'CI14x2', 14: 'CMPR'}


def tpl_images(d):
    """[(rgba image, info)] for a TPL file."""
    assert struct.unpack_from('>I', d, 0)[0] == 0x0020AF30
    n, tab = struct.unpack_from('>II', d, 4)
    out = []
    for i in range(n):
        ih, ph = struct.unpack_from('>II', d, tab + 8 * i)
        h, w, fmt, off = struct.unpack_from('>HHII', d, ih)
        pal = None
        if ph:
            cnt, _, _, pfmt, poff = struct.unpack_from('>HBBII', d, ph)
            pal = _palette(d[poff:poff + 2 * cnt], pfmt)
            if len(pal) < 16384:
                pal = np.concatenate([pal, np.zeros((16384 - len(pal), 4), np.uint8)])
        out.append((gx_decode(d[off:], fmt, w, h, pal), {'width': w, 'height': h, 'format': FORMAT_NAMES.get(fmt, fmt)}))
    return out


# ============================================================================ BNS (banner sound)

def bns_to_wav(d):
    assert d[:4] == b'BNS ', d[:4]
    info = d.find(b'INFO'); data = d.find(b'DATA')
    o = info + 8
    codec, loop, ch, rate = d[o], d[o + 1], d[o + 2], struct.unpack_from('>H', d, o + 4)[0]
    loop_start, nsamp = struct.unpack_from('>II', d, o + 8)
    ch_tab = struct.unpack_from('>I', d, o + 0x10)[0]
    pcm = []
    for c in range(ch):
        ci = struct.unpack_from('>I', d, info + 8 + ch_tab + 4 * c)[0]
        doff, coff = struct.unpack_from('>II', d, info + 8 + ci)
        coefs = struct.unpack_from('>16h', d, info + 8 + coff)
        start = data + 8 + doff
        pcm.append(dsp_decode(d[start:], coefs, nsamp))
    n = min(len(p) for p in pcm)
    arr = np.stack([p[:n] for p in pcm], 1)
    return wav_bytes(arr, rate, (loop_start, n) if loop else None)


# ============================================================================ RWAV / BRFNT

def rwav_to_wav(d):
    """Nintendo RWAV (HOME-menu speaker sounds): PCM8, PCM16 or DSP ADPCM."""
    assert d[:4] == b'RWAV'
    info_off, _, data_off = struct.unpack_from('>III', d, 0x10)
    base = info_off + 8
    fmt, loop, ch = d[base], d[base + 1], d[base + 2]
    rate = struct.unpack_from('>H', d, base + 4)[0]
    loop_start, loop_end, ctab = struct.unpack_from('>III', d, base + 8)
    nsamp = loop_end
    pcm = []
    for c in range(ch):
        ci = struct.unpack_from('>I', d, base + ctab + 4 * c)[0]
        doff, aoff = struct.unpack_from('>II', d, base + ci)
        start = data_off + 8 + doff
        if fmt == 2:
            coefs = struct.unpack_from('>16h', d, base + aoff)
            pcm.append(dsp_decode(d[start:], coefs, nsamp))
        elif fmt == 1:
            pcm.append(np.frombuffer(d, '>i2', nsamp, start).astype(np.int16))
        else:
            pcm.append((np.frombuffer(d, np.int8, nsamp, start).astype(np.int16) << 8))
    n = min(len(p) for p in pcm)
    return wav_bytes(np.stack([p[:n] for p in pcm], 1), rate, (loop_start, n) if loop else None)


def brfnt_sheets(d):
    """Glyph sheet images of a BRFNT font."""
    o = d.find(b'TGLP')
    if o < 0: return []
    sheet_size, nsheets, fmt, _, _, sw, sh, data = struct.unpack_from('>IHHHHHHI', d, o + 12)
    return [gx_decode(d[data + i * sheet_size:], fmt & 0x7FFF, sw, sh) for i in range(nsheets)]


# ============================================================================ FMOD event project

def fev_strings(d):
    """Readable dump of an FMOD Designer .fev: every length-prefixed name in file order."""
    out, i = [], 0
    while i + 4 < len(d):
        n = struct.unpack_from('<I', d, i)[0]
        if 2 <= n <= 200 and i + 4 + n <= len(d) and d[i + 4 + n - 1] == 0:
            s = d[i + 4:i + 4 + n - 1]
            if all(32 <= c < 127 for c in s):
                out.append(s.decode('ascii')); i += 4 + n; continue
        i += 1
    return out
