"""Nintendo THP movies (fmv*/**/*.thp) -> MJPEG AVI + PCM WAV, without re-encoding the video.

THP (big-endian): 'THP\\0', u32 version, u32 max buffer, u32 max audio samples, f32 fps, u32 frames,
u32 first frame size, u32 data size, u32 component offset, u32 offsets offset, u32 first frame offset,
u32 last frame offset. Components: u32 count, u8 types[16] (0 video, 1 audio, 0xFF none), then per
component: video {u32 w, u32 h[, u32 type (1.1)]}, audio {u32 channels, u32 rate, u32 samples[, u32 n (1.1)]}.
Frame: u32 next frame size, u32 previous frame size, u32 size per component, then the component data.
Video data is a baseline JPEG. Audio data: u32 bytes per channel, u32 samples, s16 coefs[16] per
channel (two sets), s16 hist1/hist2 per channel, then each channel's DSP ADPCM block.
"""
import struct
import numpy as np
from .audio import dsp_decode, wav_bytes


class Thp:
    def __init__(self, data):
        d = self.d = data
        assert d[:4] == b'THP\0', d[:4]
        (self.version, self.max_buf, self.max_audio, self.fps, self.nframes, self.first_size, self.data_size,
         comp_off, self.offsets_off, self.first_off, self.last_off) = struct.unpack_from('>IIIfIIIIIII', d, 4)
        ncomp = struct.unpack_from('>I', d, comp_off)[0]
        types = d[comp_off + 4: comp_off + 20]
        o = comp_off + 20
        v11 = self.version >= 0x11000
        self.components = []
        self.width = self.height = 0
        self.channels = self.rate = 0
        for i in range(ncomp):
            t = types[i]
            self.components.append(t)
            if t == 0:
                self.width, self.height = struct.unpack_from('>II', d, o); o += 12 if v11 else 8
            elif t == 1:
                self.channels, self.rate, self.audio_samples = struct.unpack_from('>III', d, o); o += 16 if v11 else 12

    def frames(self):
        """Yields (jpeg bytes, audio bytes or None) per frame."""
        d, o, size = self.d, self.first_off, self.first_size
        nc = len(self.components)
        for _ in range(self.nframes):
            if o + 8 + 4 * nc > len(d): break
            nxt = struct.unpack_from('>I', d, o)[0]
            sizes = struct.unpack_from(f'>{nc}I', d, o + 8)
            p = o + 8 + 4 * nc
            jpeg = audio = None
            for t, s in zip(self.components, sizes):
                if t == 0:
                    jpeg = standard_jpeg(d[p:p + s])
                elif t == 1:
                    audio = d[p:p + s]
                p += s
            yield jpeg, audio
            o += size
            size = nxt

    @staticmethod
    def decode_audio(blk, channels):
        """(n, channels) int16 for one frame's audio block."""
        csize, nsamp = struct.unpack_from('>II', blk, 0)
        out = []
        for c in range(channels):
            coefs = struct.unpack_from('>16h', blk, 8 + 32 * c)
            hist = struct.unpack_from('>hh', blk, 8 + 64 + 4 * c)
            start = 0x50 + csize * c
            out.append(dsp_decode(blk[start:start + csize], coefs, nsamp, hist))
        n = min(len(x) for x in out)
        return np.stack([x[:n] for x in out], 1)


def standard_jpeg(j):
    """THP frames are baseline JPEGs whose entropy-coded data is NOT byte-stuffed (0xFF is never
    followed by 0x00). Re-stuff it so ordinary decoders (browsers, players) accept the frame;
    the compressed image data itself is unchanged."""
    e = j.rfind(b'\xff\xd9')
    if e > 0: j = j[:e]
    sos = j.find(b'\xff\xda')
    if sos < 0:
        return j + b'\xff\xd9'
    hl = struct.unpack_from('>H', j, sos + 2)[0]
    head, scan = j[:sos + 2 + hl], j[sos + 2 + hl:]
    if b'\xff\x00' in scan:                          # already standard
        return j + b'\xff\xd9'
    return head + scan.replace(b'\xff', b'\xff\x00') + b'\xff\xd9'


def _chunk(fourcc, payload):
    b = fourcc + struct.pack('<I', len(payload)) + payload
    return b + (b'\0' if len(payload) & 1 else b'')


def _list(kind, payload):
    return b'LIST' + struct.pack('<I', 4 + len(payload)) + kind + payload


def thp_to_avi(data):
    """Returns (avi bytes, wav bytes or None, info dict)."""
    t = Thp(data)
    frames, pcm_parts = [], []
    for jpeg, audio in t.frames():
        frames.append(jpeg or b'')
        pcm_parts.append(Thp.decode_audio(audio, t.channels) if audio and t.channels else None)
    has_audio = any(p is not None for p in pcm_parts)
    ch = t.channels or 2
    rate_scale, rate = 1000, int(round(t.fps * 1000))
    # ---------------------------------------------------------------- movi + idx1
    movi, idx = bytearray(b'movi'), bytearray()
    total_audio = 0
    for jpeg, pcm in zip(frames, pcm_parts):
        off = len(movi)
        movi += _chunk(b'00dc', jpeg)
        idx += b'00dc' + struct.pack('<III', 0x10, off, len(jpeg))
        if has_audio:
            a = (pcm if pcm is not None else np.zeros((0, ch), np.int16)).astype('<i2').tobytes()
            off = len(movi)
            movi += _chunk(b'01wb', a)
            idx += b'01wb' + struct.pack('<III', 0x10, off, len(a))
            total_audio += len(a)
    maxf = max((len(f) for f in frames), default=0)
    nstreams = 2 if has_audio else 1
    avih = struct.pack('<14I', int(round(1e6 / t.fps)), int(maxf * t.fps), 0, 0x10 | 0x100, len(frames), 0, nstreams,
                       maxf + 0x10000, t.width, t.height, 0, 0, 0, 0)
    vstrh = b'vids' + b'MJPG' + struct.pack('<IHHIIIIIIIIhhhh', 0, 0, 0, 0, rate_scale, rate, 0, len(frames), maxf,
                                            0xFFFFFFFF, 0, 0, 0, t.width, t.height)
    vstrf = struct.pack('<IiiHH4sIiiII', 40, t.width, t.height, 1, 24, b'MJPG', t.width * t.height * 3, 0, 0, 0, 0)
    hdrl = _chunk(b'avih', avih) + _list(b'strl', _chunk(b'strh', vstrh) + _chunk(b'strf', vstrf))
    if has_audio:
        ba = 2 * ch
        astrh = b'auds' + b'\0\0\0\0' + struct.pack('<IHHIIIIIIIIhhhh', 0, 0, 0, 0, ba, t.rate * ba, 0,
                                                    total_audio // ba, 0x10000, 0xFFFFFFFF, ba, 0, 0, 0, 0)
        astrf = struct.pack('<HHIIHHH', 1, ch, t.rate, t.rate * ba, ba, 16, 0)
        hdrl += _list(b'strl', _chunk(b'strh', astrh) + _chunk(b'strf', astrf))
    body = b'AVI ' + _list(b'hdrl', hdrl) + b'LIST' + struct.pack('<I', len(movi)) + bytes(movi) + _chunk(b'idx1', bytes(idx))
    avi = b'RIFF' + struct.pack('<I', len(body)) + body
    wav = None
    if has_audio:
        pcm = np.concatenate([p for p in pcm_parts if p is not None], 0)
        wav = wav_bytes(pcm, t.rate)
    info = {'width': t.width, 'height': t.height, 'fps': round(t.fps, 3), 'frames': len(frames),
            'duration': round(len(frames) / t.fps, 2), 'audio': {'channels': ch, 'rate': t.rate} if has_audio else None}
    return avi, wav, info
