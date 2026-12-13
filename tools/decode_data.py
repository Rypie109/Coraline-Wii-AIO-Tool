"""Decode the game's binary data files into readable text.

usage: python -I decode_data.py <game files dir> <out dir> [schemas.json] [hashdb.json]
Writes:
  <out>/descriptors/<path>.txt   every .ddf descriptor record, fields named from schemas.json
  <out>/archetypes/<path>.txt    every archetype and component in .at files
  <out>/strings/<path>.tsv       string tables: hash, key name (if known), text
  <out>/script_api.txt           native functions the scripts can call, with C++ implementations
  <out>/REPORT.txt               per-file parse status (every parse must end exactly at EOF)
"""
import sys, os, glob, json, struct
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coraline import descs, hashes

def main(root, out, schemas_path, db_path):
    schemas = json.load(open(schemas_path, encoding='utf-8'))
    db = hashes.HashDB.load(db_path) if os.path.exists(db_path) else None
    dd = descs.DescDecoder(schemas, db)
    report = []
    def dest(kind, rel, ext):
        p = os.path.join(out, kind, rel.rsplit('.', 1)[0] + ext)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        return p
    for path in sorted(glob.glob(os.path.join(root, '**', '*'), recursive=True)):
        if os.path.isdir(path): continue
        rel = os.path.relpath(path, root).replace(os.sep, '/')
        ext = os.path.splitext(path)[1].lower()
        data = open(path, 'rb').read()
        binary = len(data) >= 4 and struct.unpack_from('>I', data, 0)[0] == descs.MAGIC
        try:
            if ext == '.ddf' and binary:
                recs = descs.parse_ddf(data)
                typed = sum(1 for r in recs if r['type'] in dd.types)
                with open(dest('descriptors', rel, '.txt'), 'w', encoding='utf-8') as f:
                    for r in recs: f.write('\n'.join(dd.decode(r)) + '\n\n')
                report.append(f'{rel}: {len(recs)} descriptor records, {typed} of a known type')
            elif ext == '.at' and binary:
                lines = descs.parse_at(data, schemas, db)
                with open(dest('archetypes', rel, '.txt'), 'w', encoding='utf-8') as f:
                    f.write('\n'.join(lines) + '\n')
                n = sum(1 for l in lines if l.startswith('archetype '))
                report.append(f'{rel}: {n} archetypes, {sum(1 for l in lines if l.startswith("  component "))} components')
            elif ext in ('.txt', '.cre') and binary:
                rows, rest = descs.parse_strings(data)
                with open(dest('strings', rel, '.tsv'), 'w', encoding='utf-8') as f:
                    f.write('hash\tkey\ttext\n')
                    for h, t in rows:
                        k = db.get(h, '') if db else ''
                        f.write(f'{h:08x}\t{k}\t' + t.replace('\t', '\\t').replace('\n', '\\n') + '\n')
                report.append(f'{rel}: {len(rows)} strings' + (f', {rest} trailing bytes' if rest else ''))
        except Exception as ex:
            report.append(f'{rel}: FAILED ({ex})')
    with open(os.path.join(out, 'script_api.txt'), 'w', encoding='utf-8') as f:
        f.write('Native functions registered for Deimos scripts (DScriptMgr::AddFunction / AddClassFunction)\n')
        f.write('script name | class table | params (-1 = variable) | C++ implementation | registered in\n\n')
        for n in sorted(schemas['natives'], key=lambda n: ((n.get('class') or ''), n.get('name') or '')):
            f.write(f"{n.get('qualified') or n.get('name')} | {n.get('class') or '-'} | {n.get('nparams')} | {n.get('impl')} | {n.get('registered_in')}\n")
    with open(os.path.join(out, 'REPORT.txt'), 'w', encoding='utf-8') as f:
        f.write('\n'.join(report) + '\n')
    print('\n'.join(report))

if __name__ == '__main__':
    here = os.path.dirname(os.path.abspath(__file__))
    a = sys.argv
    main(a[1], a[2], a[3] if len(a) > 3 else os.path.join(here, 'schemas.json'),
         a[4] if len(a) > 4 else os.path.join(here, 'hashdb.json'))
