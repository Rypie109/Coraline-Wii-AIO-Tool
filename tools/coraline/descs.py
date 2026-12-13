"""Decoders for the 0x1BADBABE binary data files: descriptors (.ddf), archetypes (.at) and
string tables (.txt). Layouts recovered from DescMgr::LoadFile, ArchetypeMgr::LoadFile and
StringMgr (descmgr.cpp, archetypes.cpp, stringmgr.cpp); field meaning from schemas.json.
"""
import struct, math

MAGIC = 0x1BADBABE
DEG = 0.01745329238474369

def u32(b, o): return struct.unpack_from('>I', b, o)[0]
def s32(b, o): return struct.unpack_from('>i', b, o)[0]
def f32(b, o): return struct.unpack_from('>f', b, o)[0]

def fnum(x):
    if x != x or x in (float('inf'), float('-inf')): return repr(x)
    return f'{x:.6g}'

def guess_word(b, o, db):
    """Best-effort rendering of an untyped 32-bit word."""
    v = u32(b, o)
    if v == 0: return '0'
    n = db.get(v) if db else None
    if n is not None: return f'H"{n}"' + (' (guessed name)' if db.is_guess(v) else '')
    f = f32(b, o)
    if 1e-5 < abs(f) < 1e7 and (v & 0xFFFF) != 0xFFFF:
        return fnum(f)
    if v < 0x10000: return str(v)
    if v > 0xFFFF0000: return str(s32(b, o))
    return f'0x{v:08x}'

def cstr_at(b, o, n):
    raw = b[o:o + n].split(b'\0', 1)[0]
    return raw.decode('latin1')

# ----------------------------------------------------------------------------- descriptors

def parse_ddf(data):
    if u32(data, 0) != MAGIC: raise ValueError('not a binary descriptor file')
    out, p = [], 4
    while p < len(data):
        rid, rtype, w2, w3, _ptr = struct.unpack_from('>5I', data, p)
        size = u32(data, p + 20)
        out.append({'id': rid, 'type': rtype, 'w2': w2, 'w3': w3, 'data': data[p + 24: p + 24 + size]})
        p += 24 + size
    return out

class DescDecoder:
    def __init__(self, schemas, db):
        self.types = {int(k, 16): v for k, v in schemas['desc_types'].items()}
        self.db = db

    def hname(self, v):
        n = self.db.get(v) if self.db else None
        if n is None: return f'H#{v:08x}'
        return f'H"{n}"' + ('?' if self.db.is_guess(v) else '')

    def field_value(self, f, b, o):
        t = f['type']
        width = {6: 12, 12: 16, 10: 4 * max(1, f['stride']), 11: 1}.get(t, 4)
        if o + width > len(b): return '<out of range>'
        if t == 2: return str(s32(b, o))
        if t == 3: return f'{fnum(f32(b, o) / DEG)} deg'
        if t == 4: return f'{fnum(math.degrees(math.acos(max(-1, min(1, f32(b, o))))))} deg (stored as cos)'
        if t == 5: return f'{fnum(2 * math.degrees(math.acos(max(-1, min(1, f32(b, o))))))} deg (stored as cos of half)'
        if t == 6: return '(' + ', '.join(fnum(f32(b, o + 4 * i)) for i in range(3)) + ')'
        if t == 7: return 'true' if u32(b, o) else 'false'
        if t == 9: return self.hname(u32(b, o))
        if t == 10: return '[' + ', '.join(self.hname(u32(b, o + 4 * i)) for i in range(max(1, f['stride']))) + ']'
        if t == 11: return '"' + cstr_at(b, o, f['stride'] or 32) + '"'
        if t == 12: return 'rgba(' + ', '.join(str(round(f32(b, o + 4 * i) * 255)) for i in range(4)) + ')'
        if t == 13:
            i = s32(b, o); nm = f['names'][i] if 0 <= i < len(f['names']) else None
            return f'{nm} ({i})' if nm else str(i)
        if t == 14:
            v = u32(b, o); bits = [n for i, n in enumerate(f['names']) if n and v & (1 << i)]
            return '|'.join(bits) if bits else f'0x{v:x}'
        if t == 15: return f'{s32(b, o)} (custom: {f["parser"]})'
        return fnum(f32(b, o))

    def decode(self, rec):
        sch = self.types.get(rec['type'])
        b = rec['data']
        head = f'[{sch["name"] if sch else f"type #{rec["type"]:08x}"}] {self.hname(rec["id"])}  ({len(b)} bytes)'
        lines = [head]
        if not sch or not sch['fields']:
            if sch and sch['xml_tags']:
                lines.append('  # hand-parsed type; XML tags read by its parser: ' +
                             ', '.join(sorted({t['tag'] for t in sch['xml_tags']})))
            s = cstr_at(b, 0, 64)
            if len(s) >= 3 and s.isprintable(): lines.append(f'  +0x00 name? "{s}"')
            for o in range(0, len(b) - 3, 4):
                lines.append(f'  +0x{o:03x} {guess_word(b, o, self.db)}')
            return lines
        fields = sch['fields']
        i = 0
        while i < len(fields):
            f = fields[i]
            if f['type'] == 0:                                    # row group
                j = i + 1
                while j < len(fields) and fields[j]['type'] != 0: j += 1
                members = fields[i + 1: j]
                if f['key_attr'] and f['names']:                  # rows indexed by keyword
                    bases = [(f'{f["name"]}[{nm}]', f['offset'] + f['stride'] * k) for k, nm in enumerate(f['names'])]
                elif f['stride']:                                 # auto-incremented rows
                    n = s32(b, f['counter_offset']) if f['counter_offset'] + 4 <= len(b) else 0
                    n = max(0, min(n, f['count']))
                    lines.append(f'  {f["name"]}: {n} row(s)')
                    bases = [(f'{f["name"]}[{k}]', f['offset'] + f['stride'] * k) for k in range(n)]
                else:
                    bases = [(f['name'], 0)]
                for label, base in bases:
                    for m in members:
                        lines.append(f'  {label}.{m["name"]} = {self.field_value(m, b, base + m["offset"])}')
                i = j
                continue
            lines.append(f'  {f["name"]} = {self.field_value(f, b, f["offset"])}')
            i += 1
        return lines

# ----------------------------------------------------------------------------- archetypes

COMP_FLOAT = {1, 11, 12, 13, 16}

def parse_at(data, schemas, db):
    """Returns text lines describing every archetype and component in an .at file."""
    if u32(data, 0) != MAGIC: raise ValueError('not a binary archetype file')
    comps = {int(k, 16): v for k, v in schemas['components'].items()}
    def hname(v):
        n = db.get(v) if db else None
        return f'H#{v:08x}' if n is None else f'H"{n}"' + ('?' if db.is_guess(v) else '')
    lines, shared, p = [], [], 4
    while p < len(data):
        count = u32(data, p); p += 4
        for _ in range(count):
            h = data[p: p + 88]; p += 88
            name, flags, ncomp = u32(h, 0), u32(h, 4), u32(h, 8)
            fac, upd, evt = u32(h, 76), u32(h, 80), u32(h, 84)
            lines.append(f'archetype {hname(name)}  flags=0x{flags:08x}  factory={hname(fac) if fac else "-"}'
                         f'  updatescript={hname(upd) if upd else "-"}  eventscript={hname(evt) if evt else "-"}')
            for _c in range(ncomp):
                ctype = u32(data, p + 4)
                size = u32(data, p + 12)
                body = data[p + 16: p + 16 + size]
                p += 16 + size
                sch = comps.get(ctype)
                lines.append(f'  component {hname(ctype)}  ({size} bytes)' + ('' if sch else '  [no schema]'))
                fields = sch['fields'] if sch else []
                offs = sorted({fl['offset'] for fl in fields} | {size})
                for fl in fields:
                    o, t = fl['offset'], fl['type']
                    fname = hname(int(fl['name_hash'], 16))
                    if o + 4 > len(body): lines.append(f'    {fname} = <out of range>'); continue
                    if t in COMP_FLOAT: v = fnum(f32(body, o))
                    elif t == 2:
                        w = u32(body, o); n = db.get(w) if db and w > 0xFFFF else None
                        v = f'{s32(body, o)}' + (f' / {hname(w)}' if n else '')
                    elif t == 10: v = 'true' if u32(body, o) else 'false'
                    elif t == 3: v = '(' + ', '.join(fnum(f32(body, o + 4 * k)) for k in range(3)) + ')'
                    elif t == 7: v = 'pos(' + ', '.join(fnum(f32(body, o + 4 * k)) for k in range(3)) + ') quat(' + ', '.join(fnum(f32(body, o + 12 + 4 * k)) for k in range(4)) + ')'
                    elif t == 8: v = 'min(' + ', '.join(fnum(f32(body, o + 4 * k)) for k in range(3)) + ') max(' + ', '.join(fnum(f32(body, o + 12 + 4 * k)) for k in range(3)) + ')'
                    elif t in (14, 15):
                        nxt = next(x for x in offs if x > o); n = max(1, min(4, (nxt - o) // 4))
                        v = '(' + ', '.join(str(s32(body, o + 4 * k)) for k in range(n)) + ')'
                    elif t in (6, 9): v = '<table, see below>'
                    else: v = f'0x{u32(body, o):08x}'
                    lines.append(f'    {fname} = {v}')
                for fl in fields:                                   # trailing tables, in schema order
                    if fl['type'] not in (6, 9): continue
                    idx = s32(data, p); p += 4
                    fname = hname(int(fl['name_hash'], 16))
                    if idx == -1:
                        rows, rowbytes = u32(data, p), u32(data, p + 4); p += 8
                        blob = data[p: p + rows * rowbytes + 4]; p += rows * rowbytes + 4
                        shared.append(blob)
                        lines.append(f'    table {fname}: {rows} rows x {rowbytes} bytes (shared #{len(shared) - 1})')
                        for r in range(min(rows, 64)):
                            ro = 4 + r * rowbytes
                            lines.append('      ' + ' '.join(guess_word(blob, ro + 4 * k, db) for k in range(rowbytes // 4)))
                        if rows > 64: lines.append(f'      ... {rows - 64} more rows')
                    else:
                        lines.append(f'    table {fname}: shared #{idx}')
    return lines

def parse_at_structured(data, schemas):
    """{archetype hash: [(component type, body bytes, [schema field dicts])]} for an .at file."""
    if u32(data, 0) != MAGIC: raise ValueError('not a binary archetype file')
    comps = {int(k, 16): v for k, v in schemas['components'].items()}
    out, p = {}, 4
    while p < len(data):
        count = u32(data, p); p += 4
        for _ in range(count):
            h = data[p: p + 88]; p += 88
            name, ncomp = u32(h, 0), u32(h, 8)
            lst = out.setdefault(name, [])
            for _c in range(ncomp):
                ctype, size = u32(data, p + 4), u32(data, p + 12)
                body = data[p + 16: p + 16 + size]
                p += 16 + size
                fields = comps.get(ctype, {}).get('fields', [])
                lst.append((ctype, body, fields))
                for fl in fields:                                   # skip trailing tables
                    if fl['type'] not in (6, 9): continue
                    idx = s32(data, p); p += 4
                    if idx == -1:
                        rows, rowbytes = u32(data, p), u32(data, p + 4)
                        p += 8 + rows * rowbytes + 4
    return out

# ----------------------------------------------------------------------------- string tables

def parse_strings(data):
    """Localised string table: u32 magic, then (u32 hash, u32 length incl. NUL, bytes) records."""
    if u32(data, 0) != MAGIC: raise ValueError('not a binary string table')
    out, p = [], 4
    while p + 8 <= len(data):
        h, n = u32(data, p), u32(data, p + 4)
        raw = data[p + 8: p + 8 + n].split(b'\0', 1)[0]
        try: text = raw.decode('utf-8')
        except UnicodeDecodeError: text = raw.decode('latin1')
        out.append((h, text))
        p += 8 + n
    return out, len(data) - p
