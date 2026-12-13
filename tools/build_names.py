"""Build tools/hashdb.json: every name we can tie to a Crc32 hash.

usage: python -I build_names.py <game files dir> <Coraline_Wii.elf> [out.json]
"""
import sys, os, glob, collections
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coraline import hashes, dscript, namerecover
from coraline.vaps import Vaps

def main(root, elf, out):
    db = hashes.build(root, elf)
    print('exact names:', len(db.names))
    roles = collections.defaultdict(set)
    script_strings = []
    for p in glob.glob(os.path.join(root, '**', '*.ds'), recursive=True):
        s = dscript.Script(open(p, 'rb').read())
        for f in s.funcs:
            roles['function'].add(f.name_hash)
            for i in f.ins:
                if i.op in (7, 8): roles['global'].add(i.ext[0])
                elif i.op == 9: roles['global'].update(i.ext)
                elif i.op in (23, 25): roles['field'].add(i.ext[0])
                elif i.op == 5: roles['hashconst'].add(i.ext[0])
                elif i.op == 4: script_strings.append(i.ext[0])
    targets = set().union(*roles.values())
    seeds = list(script_strings)
    for p in glob.glob(os.path.join(root, '**', '*'), recursive=True):
        if os.path.isdir(p): continue
        seeds.append(os.path.basename(p).rsplit('.', 1)[0])
        if os.path.splitext(p)[1].lower() in ('.ddf', '.at'):
            seeds += list(hashes.cstrings(open(p, 'rb').read(), 3))
    strm = os.path.join(root, 'global', 'a_strm_s.wii')
    if os.path.exists(strm):
        for _, blob in Vaps(strm).items():
            seeds.append(blob[:32].split(b'\0')[0].decode('latin1'))
    resolved = [db.names[h] for h in targets if h in db.names]
    seeds += resolved
    prefix_names = resolved + [s for s in seeds if '_' in s]
    accepted, _ = namerecover.attack(db, targets, seeds, prefix_names)
    for r, hs in sorted(roles.items()):
        ex = sum(1 for h in hs if db.kind.get(h) == 'exact'); gu = sum(1 for h in hs if db.kind.get(h) == 'guess')
        print(f'  {r:10s} {len(hs):5d} referenced: {ex:5d} exact, {gu:5d} guessed, {len(hs)-ex-gu:5d} unresolved')
    db.save(out)
    print('wrote', out)

if __name__ == '__main__':
    here = os.path.dirname(os.path.abspath(__file__))
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else os.path.join(here, 'hashdb.json'))
