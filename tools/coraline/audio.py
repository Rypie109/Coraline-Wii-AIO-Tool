"""FMOD FSB4 sound banks (bgm/*.wii, vo/vo_*.wii, snd_wii/*.fsb) and Nintendo DSP ADPCM decoding.

FSB4 layout (little-endian):
    +0x00 'FSB4'  +0x04 u32 sample count  +0x08 u32 sample-header bytes  +0x0C u32 data bytes
    +0x10 u32 version (0x40000)  +0x14 u32 header flags  +0x18 8 bytes  +0x20 16-byte hash
    +0x30 sample headers, then the sample data in the same order
Sample header: u16 size, char[30] name, u32 samples, u32 data bytes, u32 loop start, u32 loop end,
    u32 mode, u32 rate, u16 volume, s16 pan, u16 priority, u16 channels, f32 min/max distance,
    u32 var freq, u16 var vol, s16 var pan (0x50 bytes), then for GC ADPCM one 0x2E-byte block per
    channel: s16 coefs[16] (big-endian), u16 gain, u16 initial ps, s16 hist1, s16 hist2, 6 bytes loop
    context. Every sample on this disc is mode bit 0x02000000 (FSOUND_GCADPCM); stereo data is
    interleaved every 2 bytes.
"""
import struct
import numpy as np

GCADPCM, MONO, STEREO, LOOP_NORMAL = 0x02000000, 0x20, 0x40, 0x02


class FsbSample:
    __slots__ = ('name', 'samples', 'nbytes', 'loop_start', 'loop_end', 'mode', 'rate', 'channels',
                 'coefs', 'hist', 'offset', 'volume', 'pan')


def parse_fsb4(d):
    assert d[:4] == b'FSB4', d[:4]
    ns, shs, dsz, ver, flags = struct.unpack_from('<5I', d, 4)
    out, o = [], 0x30
    data = 0x30 + shs
    first = None
    for i in range(ns):
        s = FsbSample()
        if flags & 2 and i > 0:                         # basic headers: length + data size only
            s.samples, s.nbytes = struct.unpack_from('<II', d, o); o += 8
            for k in ('name', 'loop_start', 'loop_end', 'mode', 'rate', 'channels', 'coefs', 'hist', 'volume', 'pan'):
                setattr(s, k, getattr(first, k))
            s.name = f'{first.name}_{i}'
        else:
            size = struct.unpack_from('<H', d, o)[0]
            s.name = d[o + 2:o + 32].split(b'\0')[0].decode('latin1')
            (s.samples, s.nbytes, s.loop_start, s.loop_end, s.mode, s.rate) = struct.unpack_from('<6I', d, o + 32)
            s.volume, s.pan = struct.unpack_from('<Hh', d, o + 56)
            s.channels = struct.unpack_from('<H', d, o + 62)[0] or 1
            s.coefs, s.hist = [], []
            for c in range(s.channels):
                co = o + 0x50 + 0x2E * c
                if co + 0x2E <= o + size:
                    s.coefs.append(struct.unpack_from('>16h', d, co))
                    s.hist.append(struct.unpack_from('>hh', d, co + 0x24))
            o += size
            if first is None: first = s
        s.offset = data
        data += s.nbytes
        out.append(s)
    return out


def dsp_decode(buf, coefs, nsamples, hist=(0, 0)):
    """Decode one channel of Nintendo DSP ADPCM (8-byte frames, 14 samples each) to int16."""
    nframes = -(-nsamples // 14)
    raw = np.frombuffer(buf, np.uint8, min(len(buf) // 8, nframes) * 8).reshape(-1, 8)
    nframes = len(raw)
    if nframes == 0:
        return np.zeros(0, np.int16)
    ps = raw[:, 0].astype(np.int64)
    nib = np.empty((nframes, 14), np.int64)
    nib[:, 0::2] = raw[:, 1:] >> 4
    nib[:, 1::2] = raw[:, 1:] & 15
    nib[nib >= 8] -= 16
    scale = (1 << (ps & 15))[:, None]
    e = ((nib * scale) << 11) + 1024                     # per-sample constant term
    co = np.array(coefs, np.int64).reshape(8, 2)
    pi = np.minimum(ps >> 4, 7)
    c1 = np.repeat(co[pi, 0], 14).tolist()
    c2 = np.repeat(co[pi, 1], 14).tolist()
    e = e.reshape(-1).tolist()
    n = min(nsamples, len(e))
    out = [0] * n
    h1, h2 = hist
    for i in range(n):
        s = (e[i] + c1[i] * h1 + c2[i] * h2) >> 11
        if s > 32767: s = 32767
        elif s < -32768: s = -32768
        out[i] = s
        h2 = h1; h1 = s
    return np.array(out, np.int16)


def decode_sample(d, s: FsbSample):
    """(n, channels) int16 PCM."""
    if not (s.mode & GCADPCM):
        raise ValueError(f'unsupported FSB mode 0x{s.mode:08x}')
    blob = d[s.offset: s.offset + s.nbytes]
    ch = s.channels
    if ch == 1:
        chans = [blob]
    else:                                                # 2-byte interleave
        a = np.frombuffer(blob, np.uint8, len(blob) // (2 * ch) * 2 * ch).reshape(-1, ch, 2)
        chans = [a[:, c, :].tobytes() for c in range(ch)]
    pcm = [dsp_decode(chans[c], s.coefs[c], s.samples, s.hist[c] if c < len(s.hist) else (0, 0)) for c in range(ch)]
    n = min(len(p) for p in pcm)
    return np.stack([p[:n] for p in pcm], 1)


def wav_bytes(pcm, rate, loop=None):
    """16-bit PCM WAV; loop=(start, end) adds a 'smpl' chunk so players and samplers know the loop."""
    n, ch = pcm.shape
    data = pcm.astype('<i2').tobytes()
    fmt = struct.pack('<HHIIHH', 1, ch, rate, rate * ch * 2, ch * 2, 16)
    chunks = b'fmt ' + struct.pack('<I', len(fmt)) + fmt
    if loop is not None:
        smpl = struct.pack('<9I', 0, 0, int(1e9 / rate), 60, 0, 0, 0, 1, 0) + struct.pack('<6I', 0, 0, loop[0], loop[1], 0, 0)
        chunks += b'smpl' + struct.pack('<I', len(smpl)) + smpl
    chunks += b'data' + struct.pack('<I', len(data)) + data
    return b'RIFF' + struct.pack('<I', 4 + len(chunks)) + b'WAVE' + chunks
