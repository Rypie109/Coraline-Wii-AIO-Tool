"""Write ida/filemap.txt: the start address of each original object file's .text, from the
ELF symbol table's per-file section symbols. decomp_all.py / decomp_files.py use it to split
the decompile back into source files.

usage: python -I make_filemap.py <Coraline_Wii.elf> <out filemap.txt>
"""
import struct, sys

def main(elf_path, out_path):
    f = open(elf_path, 'rb').read()
    shoff = struct.unpack('>I', f[0x20:0x24])[0]
    shentsize, shnum, shstrndx = struct.unpack('>HHH', f[0x2E:0x34])
    secs = [struct.unpack('>10I', f[shoff + i * shentsize: shoff + i * shentsize + 40]) for i in range(shnum)]
    def cstr(base, o):
        e = f.index(b'\0', base + o); return f[base + o:e].decode('latin1')
    names = [cstr(secs[shstrndx][4], s[0]) for s in secs]
    sym, strt = secs[names.index('.symtab')], secs[names.index('.strtab')]
    cur, seen, starts = None, {}, []
    for i in range(sym[5] // 16):
        st_name, st_value, _, st_info, _, st_shndx = struct.unpack('>IIIBBH', f[sym[4] + i * 16: sym[4] + i * 16 + 16])
        typ = st_info & 0xF
        if typ == 4:                                            # STT_FILE
            n = cstr(strt[4], st_name)
            seen[n] = seen.get(n, 0) + 1
            stem, _, ext = n.rpartition('.')
            cur = n if seen[n] == 1 else f'{stem}_{seen[n]}.{ext}'
        elif typ == 3 and cur and st_shndx < len(names) and names[st_shndx] in ('.text', '.init'):
            starts.append((st_value, cur))                      # STT_SECTION of that object file
    starts.sort()
    with open(out_path, 'w') as out:
        for a, n in starts: out.write(f'{a:08x} {n}\n')
    print(f'{len(starts)} object files -> {out_path}')

if __name__ == '__main__':
    main(sys.argv[1], sys.argv[2])
