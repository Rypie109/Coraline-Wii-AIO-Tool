import struct, sys
f = open(sys.argv[1], 'rb').read()
e_shoff = struct.unpack('>I', f[0x20:0x24])[0]
e_shentsize, e_shnum, e_shstrndx = struct.unpack('>HHH', f[0x2E:0x34])
secs = []
for i in range(e_shnum):
    o = e_shoff + i * e_shentsize
    name, typ, flags, addr, off, size, link, info, align, entsize = struct.unpack('>IIIIIIIIII', f[o:o+40])
    secs.append((name, typ, flags, addr, off, size, link, info, align, entsize))
stro = secs[e_shstrndx][4]
def nm(o):
    e = f.index(b'\0', stro + o)
    return f[stro+o:e].decode()
for i, s in enumerate(secs):
    print(f"{i:2d} {nm(s[0]):24s} type={s[1]:2d} addr={s[3]:08x} off={s[4]:08x} size={s[5]:08x} link={s[6]} entsize={s[9]}")
