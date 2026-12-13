"""Build tools/schemas.json from the ELF + the IDA registration dump.

usage: python -I build_schemas.py <Coraline_Wii.elf> <syms.txt> <reg_calls.jsonl> <xml_tags.jsonl> [out.json]

schemas.json holds
  desc_types   descriptor (.ddf) types: id (Crc32 of the type name), name, struct size,
               DescriptorEntry field table (84-byte entries, see FORMATS.md) or, for types with a
               hand-written XML parser, the XML tags that parser reads
  components   archetype (.at) component types: id, struct size, ComponentStructDescEntry table
  natives      every C++ function registered for the scripts (script name -> implementation)
"""
import sys, os, json, struct, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from elfmem import Elf
from coraline import hashes

def s32(v): return v - (1 << 32) if v & 0x80000000 else v
def u32(v): return v & 0xFFFFFFFF
def f32(v): return struct.unpack('>f', struct.pack('>I', v & 0xFFFFFFFF))[0]

def class_of(mangled):
    """Class of a CodeWarrior-mangled method: GetDeimosClass__5AiNpcFv -> AiNpc."""
    import re
    m = re.search(r'__(?:Q\d)?(\d+)([A-Za-z_]\w*)', mangled)
    return m.group(2)[:int(m.group(1))] if m else None

def main(elf_path, syms, reg_path, xml_path, out):
    e = Elf(elf_path, syms)
    def cstr(p):
        return e.cstr(p) if p and e.read(p, 1) else None
    rows = [json.loads(l) for l in open(reg_path, encoding='utf-8')]
    xml = collections.defaultdict(list)
    for l in open(xml_path, encoding='utf-8'):
        r = json.loads(l)
        if 'tag' in r: xml[r['func']].append({'tag': r['tag'], 'kind': r['kind']})
    desc_types, components, natives = {}, {}, []
    for r in rows:
        k, a = r.get('kind'), r.get('args', [])
        if k == 'desc':
            name = a[1].get('str'); size = a[4].get('int')
            # type id = Crc32(type name); a few call sites compute it instead of passing a constant
            tid = u32(a[0]['int']) if 'int' in a[0] else hashes.crc(name)
            tab = a[5].get('addr'); cnt = a[6].get('int', 0)
            fields = []
            if tab:
                for i in range(cnt):
                    w = struct.unpack('>21I', e.read(tab + 84 * i, 84))
                    names = []
                    if w[4] and w[5] and w[5] < 512:
                        names = [cstr(u32(x)) for x in struct.unpack(f'>{w[5]}I', e.read(w[4], 4 * w[5]))]
                    fields.append({'type': w[0], 'offset': w[1], 'name': cstr(w[2]), 'key_attr': cstr(w[3]) if w[3] else None,
                                   'names': names, 'count': w[5], 'counter_offset': w[6], 'stride': w[7],
                                   'parser': e.sym(w[8]) if w[8] else None,
                                   'default_f': f32(w[10]), 'default_i': s32(w[11]),
                                   'default_v': [f32(x) for x in w[12:15]], 'min': f32(w[15]), 'max': f32(w[16]), 'step': f32(w[17])})
            desc_types[f'{tid:08x}'] = {'name': name, 'size': size, 'fields': fields,
                                        'xml_parser': a[2].get('name'), 'xml_tags': xml.get(a[2].get('name'), [])}
        elif k == 'component':
            cid = u32(a[0]['int']); size = a[1].get('int'); tab = a[2].get('addr'); cnt = a[3].get('int', 0)
            fields = []
            if tab:
                for i in range(cnt):
                    w = struct.unpack('>6I', e.read(tab + 24 * i, 24))
                    fields.append({'name_hash': f'{w[0]:08x}', 'type': w[1], 'offset': w[2], 'extra': list(w[3:])})
            components[f'{cid:08x}'] = {'size': size, 'factory': r['caller'], 'fields': fields}
        elif k in ('script_fn', 'script_method'):
            if k == 'script_fn':
                natives.append({'name': a[0].get('str'), 'class': None, 'nparams': s32(a[1].get('int', -1)) if 'int' in a[1] else None,
                                'impl': a[2].get('name'), 'registered_in': r['caller']})
            else:
                natives.append({'name': a[1].get('str'), 'class': class_of(r['caller']),
                                'qualified': a[2].get('str'), 'nparams': s32(a[3].get('int', -1)) if 'int' in a[3] else None,
                                'impl': a[4].get('name'), 'registered_in': r['caller']})
    # bone type names (SkelBone_TypeToString2 / StringToType, cs_skelbone.cpp): index = u16 at bone+42
    bt = e.byname['apzSkelBoneNames']
    bone_types = [cstr(u32(x)) for x in struct.unpack('>239I', e.read(bt, 4 * 239))]
    with open(out, 'w', encoding='utf-8') as f:
        json.dump({'desc_types': desc_types, 'components': components, 'natives': natives,
                   'bone_types': bone_types}, f, indent=1)
    print(f'{len(desc_types)} descriptor types, {len(components)} component types, {len(natives)} script natives -> {out}')

if __name__ == '__main__':
    here = os.path.dirname(os.path.abspath(__file__))
    main(*sys.argv[1:5], sys.argv[5] if len(sys.argv) > 5 else os.path.join(here, 'schemas.json'))
