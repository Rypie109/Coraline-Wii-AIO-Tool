"""Container format used by Coraline (Wii) level files: 'vaps' header + HashCompact table."""
import struct

def u32(b, o): return struct.unpack_from('>I', b, o)[0]

class HashCompact:
    """Compact hash table: nbuckets u32 start indices, then fixed-size elements.
    Elements begin with a u32 key; bucket = key % nbuckets."""
    def __init__(self, data, base=0):
        self.base = base
        (self.nbuckets, self.nelems, self.off_buckets, self.off_elems,
         self.esize, self.flags) = struct.unpack_from('>6I', data, base)
        self.buckets = struct.unpack_from(f'>{self.nbuckets}I', data, base + self.off_buckets)
        self.elems = []
        for i in range(self.nelems):
            o = base + self.off_elems + i * self.esize
            self.elems.append(struct.unpack_from(f'>{self.esize // 4}I', data, o))
        self.size = self.off_elems + self.nelems * self.esize

    def find(self, key):
        b = key % self.nbuckets
        start = self.buckets[b]
        end = self.buckets[b + 1] if b + 1 < self.nbuckets else self.nelems
        for e in self.elems[start:end]:
            if e[0] == key:
                return e
        return None

class Vaps:
    def __init__(self, path_or_bytes):
        self.data = open(path_or_bytes, 'rb').read() if isinstance(path_or_bytes, str) else path_or_bytes
        d = self.data
        assert d[:4] == b'vaps', d[:4]
        self.ver = struct.unpack_from('>HH', d, 4)
        self.count, self.flags, self.data_size, self.unk14, self.unk18, self.header_size = struct.unpack_from('>6I', d, 8)
        self.table = HashCompact(d, 0x20)
        # entries: (key, size, offset) offset relative to header_size
        self.entries = [(e[0], e[1], e[2]) for e in self.table.elems]

    def get(self, key):
        e = self.table.find(key)
        if e is None: return None
        return self.data[self.header_size + e[2]: self.header_size + e[2] + e[1]]

    def items(self):
        for k, sz, off in sorted(self.entries, key=lambda e: e[2]):
            yield k, self.data[self.header_size + off: self.header_size + off + sz]
