import struct, sys
f = open(sys.argv[1], 'rb').read()
e_shoff = struct.unpack('>I', f[0x20:0x24])[0]
e_shentsize, e_shnum, e_shstrndx = struct.unpack('>HHH', f[0x2E:0x34])
secs = []
for i in range(e_shnum):
    o = e_shoff + i * e_shentsize
    secs.append(struct.unpack('>IIIIIIIIII', f[o:o+40]))
shstr = secs[e_shstrndx][4]
def cstr(base, o):
    e = f.index(b'\0', base + o); return f[base+o:e].decode('latin1')
names = [cstr(shstr, s[0]) for s in secs]
sym = secs[names.index('.symtab')]; strt = secs[names.index('.strtab')]
out = []
for i in range(sym[5] // 16):
    o = sym[4] + i*16
    st_name, st_value, st_size, st_info, st_other, st_shndx = struct.unpack('>IIIBBH', f[o:o+16])
    n = cstr(strt[4], st_name)
    sec = names[st_shndx] if st_shndx < len(names) else hex(st_shndx)
    typ = st_info & 0xF
    out.append(f"{st_value:08x} {st_size:6x} {typ} {sec:10s} {n}")
open(sys.argv[2], 'w', encoding='utf-8').write('\n'.join(out))
print(len(out))
