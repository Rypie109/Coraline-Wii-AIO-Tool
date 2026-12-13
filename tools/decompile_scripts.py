"""Decompile every compiled Deimos script (.ds) under the game folder.

usage: python -I decompile_scripts.py <game files dir> <output dir> [hashdb.json]
Writes <out>/<relative path>.lua (structured pseudo-code) and .dsasm (exact listing).
"""
import sys, os, glob
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coraline import dscript, dsdecomp, hashes

def main(root, out, dbpath):
    db = hashes.HashDB.load(dbpath) if os.path.exists(dbpath) else None
    nm = dscript.Namer(db)
    tot_f = tot_flat = n = 0
    for p in sorted(glob.glob(os.path.join(root, '**', '*.ds'), recursive=True)):
        rel = os.path.relpath(p, root)
        s = dscript.Script(open(p, 'rb').read())
        text, flat = dsdecomp.decompile_script(s, nm, rel.replace(os.sep, '/'))
        base = os.path.join(out, rel)
        os.makedirs(os.path.dirname(base), exist_ok=True)
        with open(base[:-3] + '.lua', 'w', encoding='utf-8') as f:
            f.write(text)
        with open(base[:-3] + '.dsasm', 'w', encoding='utf-8') as f:
            for fn in s.funcs:
                f.write(f'\nfunction {nm.ident(fn.name_hash, "fn")}  params={fn.nparams} words={len(fn.code)}\n')
                f.write('\n'.join(dscript.disassemble(fn, nm)) + '\n')
        n += 1; tot_f += len(s.funcs); tot_flat += flat
    print(f'{n} scripts, {tot_f} functions, {tot_f - tot_flat} structured, {tot_flat} in flat goto form')

if __name__ == '__main__':
    here = os.path.dirname(os.path.abspath(__file__))
    main(sys.argv[1], sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else os.path.join(here, 'hashdb.json'))
