import sys, os, glob, struct, collections
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from coraline.vaps import Vaps
stats = collections.Counter()
examples = {}
files = glob.glob(os.path.join(sys.argv[1], '*', '*_t.wii')) + [os.path.join(sys.argv[1], 'global', 'gtex_s.wii')]
for p in files:
    v = Vaps(p)
    for k, blob in v.items():
        hdr = blob[:0x80]
        magic, f1 = struct.unpack_from('>IH', hdr, 0)
        w, h = struct.unpack_from('>HH', hdr, 6)
        lw, lh = hdr[10], hdr[11]
        extra = len(blob) - 0x80 - w*h
        key = (hex(magic), hex(f1), extra if extra in (0,1024,512,64,32) else 'x')
        stats[key] += 1
        if key not in examples: examples[key] = (os.path.basename(p), hex(k), w, h, len(blob), hdr[:48].hex())
for k, c in stats.most_common():
    print(c, k, examples[k])
