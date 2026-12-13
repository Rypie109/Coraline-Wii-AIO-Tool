"""Deimos script (.ds) loader, disassembler and decompiler.

Compiled .ds layout (big-endian):
    u32 magic 0x1BADBABE
    u32 function_count
    repeat function_count:
        u32 name_hash        Crc32(lower-case function name)
        u32 num_params       parameters arrive in registers r0..r(n-1)
        u32 code_words
        u32 code[code_words]

Instruction word: low byte = opcode, A = bits 8-15, B = bits 16-23, C = bits 24-31,
X8 = word >> 8 (signed), X16 = word >> 16 (signed). Some opcodes take extra words.
Semantics recovered from VM::RunCode (vm.cpp) in Coraline_Wii.elf.
"""
import struct

MAGIC = 0x1BADBABE

def s32(v):
    return v - 0x100000000 if v & 0x80000000 else v

OPNAMES = {
    1: 'LOADNIL', 2: 'LOADBOOL', 3: 'LOADNUM', 4: 'LOADSTR', 5: 'LOADHASH', 6: 'MOVE',
    7: 'GETGLOBAL', 8: 'SETGLOBAL', 9: 'COPYGLOBAL', 10: 'ADD', 11: 'SUB', 12: 'MUL',
    13: 'DIV', 14: 'CONCAT', 15: 'NOT', 16: 'EQ', 17: 'NE', 18: 'LT', 19: 'GT', 20: 'AND',
    21: 'OR', 22: 'NEWTABLE', 23: 'GETFIELD', 24: 'GETINDEX', 25: 'SETFIELD', 26: 'SETINDEX',
    27: 'ITERINIT', 28: 'ITERNEXT', 29: 'JMP', 30: 'JMPIF', 31: 'JMPIFNOT', 32: 'CALL',
    33: 'RET', 34: 'RETVAL', 35: 'LINE',
}
BINOPS = {10: '+', 11: '-', 12: '*', 13: '/', 14: '..', 16: '==', 17: '~=', 18: '<', 19: '>',
          20: 'and', 21: 'or'}

class Ins:
    __slots__ = ('pc', 'op', 'word', 'A', 'B', 'C', 'X8', 'X16', 'ext', 'size')
    def __init__(self, pc, word, ext, size):
        self.pc, self.word, self.ext, self.size = pc, word, ext, size
        self.op = word & 0xFF
        self.A = (word >> 8) & 0xFF
        self.B = (word >> 16) & 0xFF
        self.C = (word >> 24) & 0xFF
        sw = s32(word)
        self.X8 = sw >> 8
        self.X16 = sw >> 16

class Function:
    def __init__(self, name_hash, nparams, code):
        self.name_hash, self.nparams, self.code = name_hash, nparams, code
        self.ins = decode(code)

class Script:
    def __init__(self, data):
        magic, n = struct.unpack_from('>II', data, 0)
        if magic != MAGIC:
            raise ValueError('not a compiled Deimos script (source text?)')
        self.funcs = []
        o = 8
        for _ in range(n):
            h, npar, ncode = struct.unpack_from('>III', data, o)
            o += 12
            code = list(struct.unpack_from(f'>{ncode}I', data, o))
            o += 4 * ncode
            self.funcs.append(Function(h, npar, code))
        self.trailing = len(data) - o

def _cstring(code, i):
    raw = b''.join(struct.pack('>I', w) for w in code[i:])
    s = raw.split(b'\0', 1)[0]
    nwords = (len(s) + 4) >> 2
    return s.decode('latin1'), nwords

def decode(code):
    """Decode a function body into instructions; raises if the stream does not end exactly."""
    out, i = [], 0
    while i < len(code):
        w = code[i]
        op = w & 0xFF
        if op in (3, 5, 7, 8, 23, 25, 32):
            ext, size = (code[i + 1],), 2
        elif op == 9:
            ext, size = (code[i + 1], code[i + 2]), 3
        elif op == 4:
            s, nw = _cstring(code, i + 1)
            ext, size = (s,), 1 + nw
        elif op in OPNAMES:
            ext, size = (), 1
        else:
            raise ValueError(f'unknown opcode {op} at word {i}')
        if i + size > len(code):
            raise ValueError(f'truncated instruction at word {i}')
        out.append(Ins(i, w, ext, size))
        i += size
    return out

# ----------------------------------------------------------------------------- text output

class Namer:
    def __init__(self, hashdb=None):
        self.db = hashdb
    def raw(self, h):
        return self.db.get(h) if self.db else None
    def ident(self, h, prefix):
        n = self.raw(h)
        if n and n.replace('_', 'a').isalnum() and not n[0].isdigit():
            return n
        return f'{prefix}_{h:08x}'
    def hashconst(self, h):
        n = self.raw(h)
        return f'H"{n}"' if n is not None else f'H#{h:08x}'

def fmt_num(f):
    if f != f or f in (float('inf'), float('-inf')):
        return {'nan': '(0/0)', 'inf': '(1/0)', '-inf': '(-1/0)'}[repr(f)]
    if f == int(f) and abs(f) < 1e9:
        return str(int(f))
    return repr(round(f, 6))

def fmt_str(s):
    return '"' + s.replace('\\', '\\\\').replace('"', '\\"') + '"'

def disassemble(fn, nm):
    lines = []
    for ins in fn.ins:
        op = ins.op
        name = OPNAMES[op]
        if op in (1, 22):
            arg = f'r{ins.X8}'
        elif op == 2:
            arg = f'r{ins.A}, {bool(ins.X16)}'
        elif op == 3:
            arg = f'r{ins.X8}, {fmt_num(struct.unpack(">f", struct.pack(">I", ins.ext[0]))[0])}'
        elif op == 4:
            arg = f'r{ins.X8}, {fmt_str(ins.ext[0])}'
        elif op == 5:
            arg = f'r{ins.X8}, {nm.hashconst(ins.ext[0])}'
        elif op in (6, 15):
            arg = f'r{ins.X16}, r{ins.A}'
        elif op in (7, 8):
            arg = f'r{ins.X8}, {nm.ident(ins.ext[0], "g")}'
        elif op == 9:
            arg = f'{nm.ident(ins.ext[1], "g")} <- {nm.ident(ins.ext[0], "g")}'
        elif op in BINOPS or op in (24, 26):
            arg = f'r{ins.C}, r{ins.A}, r{ins.B}'
        elif op in (23, 25):
            arg = f'r{ins.X16}, r{ins.A}.{nm.ident(ins.ext[0], "f")}'
        elif op == 27:
            arg = f'iter r{ins.A} over r{ins.B} -> r{ins.C}'
        elif op == 28:
            arg = f'r{ins.X16} <- iter r{ins.A}'
        elif op == 29:
            arg = f'@{ins.X8}'
        elif op in (30, 31):
            arg = f'r{ins.A}, @{ins.X16}'
        elif op == 32:
            ret = s32(ins.ext[0])
            arg = f'r{ins.A}, base=r{ins.B}, nargs={ins.C}, ret={"none" if ret < 0 else "r%d" % ret}'
        elif op == 34:
            arg = f'r{ins.X8}'
        elif op == 35:
            arg = f'line {ins.X8}'
        else:
            arg = ''
        lines.append(f'  {ins.pc:5d}  {name:<10s} {arg}')
    return lines
