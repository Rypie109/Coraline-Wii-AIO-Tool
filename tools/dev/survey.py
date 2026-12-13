import sys, os, glob
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from coraline.vaps import Vaps, HashCompact
lvl = sys.argv[1]
for p in sorted(glob.glob(os.path.join(lvl, '*.wii'))):
    d = open(p, 'rb').read()
    name = os.path.basename(p)
    if d[:4] != b'vaps':
        print(f"== {name}: not vaps, first={d[:16].hex()}")
        continue
    v = Vaps(d)
    print(f"== {name}: ver={v.ver} n={v.count} flags={v.flags:08x} dsize={v.data_size:x} u18={v.unk18:08x} hdr={v.header_size:x} buckets={v.table.nbuckets} esize={v.table.esize}")
    for k, sz, off in sorted(v.entries, key=lambda e: e[2])[:6]:
        blob = v.data[v.header_size+off: v.header_size+off+min(sz, 32)]
        print(f"   key={k:08x} size={sz:8x} off={off:8x}  {blob.hex()}")
    if len(v.entries) > 6: print(f"   ... {len(v.entries)} entries")
