import struct, bisect
class Elf:
    def __init__(self, path, symfile=None):
        self.f = open(path, 'rb').read()
        f = self.f
        shoff = struct.unpack('>I', f[0x20:0x24])[0]
        shentsize, shnum, shstrndx = struct.unpack('>HHH', f[0x2E:0x34])
        self.secs = []
        for i in range(shnum):
            o = shoff + i*shentsize
            name, typ, flags, addr, off, size = struct.unpack('>IIIIII', f[o:o+24])
            if addr and typ == 1:
                self.secs.append((addr, size, off))
        self.syms = {}; self.byname = {}
        if symfile:
            for line in open(symfile, encoding='utf-8'):
                p = line.split(None, 4)
                if len(p) == 5 and p[3] in ('.text', '.data', '.rodata', '.sdata', '.sdata2', '.bss', '.sbss'):
                    a = int(p[0], 16)
                    self.syms.setdefault(a, p[4].strip()); self.byname[p[4].strip()] = a
        self.addrs = sorted(self.syms)
    def read(self, addr, n):
        for a, s, o in self.secs:
            if a <= addr < a + s:
                return self.f[o + addr - a: o + addr - a + n]
        return None
    def u32(self, addr): return struct.unpack('>I', self.read(addr, 4))[0]
    def sym(self, addr):
        i = bisect.bisect_right(self.addrs, addr) - 1
        if i < 0: return hex(addr)
        a = self.addrs[i]
        return self.syms[a] + (f'+{addr-a:x}' if addr != a else '')
    def cstr(self, addr):
        b = self.read(addr, 256)
        return b.split(b'\0')[0].decode('latin1') if b else None
