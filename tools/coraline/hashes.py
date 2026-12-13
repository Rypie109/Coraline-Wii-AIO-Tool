"""Artifact::Crc32 hashing and a reverse-lookup dictionary.

Hash = standard reflected CRC-32 (zlib) of the name with ASCII A-Z folded to a-z
(Artifact::Crc32::Set with the lower-case flag, crc32.cpp). Init 0xFFFFFFFF, final xor.

Names come from three sources, kept apart so output can say how sure it is:
  'exact'   - string seen verbatim in the ELF or in a string-bearing data file
  'guess'   - produced by the dictionary attack in namerecover.py (verify before trusting)
"""
import zlib, re, os, glob, json

def crc(s, lower=True):
    if isinstance(s, str): s = s.encode('latin1')
    if lower: s = s.lower() if s.isascii() else bytes(c + 32 if 65 <= c <= 90 else c for c in s)
    return zlib.crc32(s) & 0xFFFFFFFF

IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
NAMEISH = re.compile(r'^[A-Za-z0-9_][A-Za-z0-9_ .\-/\\:]*$')
_CSTR = re.compile(rb'(?<![\x20-\x7e])([\x20-\x7e]{2,200})\x00')
_ANYSTR = re.compile(rb'[\x20-\x7e]{1,200}')

def cstrings(blob, minlen=2):
    for m in _CSTR.finditer(blob):
        s = m.group(1).decode('latin1')
        if len(s) >= minlen: yield s

class HashDB:
    def __init__(self):
        self.names = {}     # hash -> name
        self.kind = {}      # hash -> 'exact' | 'guess'
    def add(self, s, kind='exact'):
        s = s.strip()
        if not s or len(s) > 200: return False
        h = crc(s)
        if h in self.names and (self.kind[h] == 'exact' or kind == 'guess'):
            return False
        self.names[h] = s; self.kind[h] = kind
        return True
    def add_name_and_parts(self, s, kind='exact'):
        if NAMEISH.match(s) and not is_sentence(s): self.add(s, kind)   # never store whole sentences
        for part in re.split(r'[^A-Za-z0-9_]+', s):
            if part and IDENT.match(part): self.add(part, kind)
        for part in re.split(r'[/\\]', s):
            if part and NAMEISH.match(part) and not is_sentence(part):
                self.add(part, kind); self.add(part.rsplit('.', 1)[0], kind)
    def get(self, h, default=None):
        return self.names.get(h, default)
    def is_guess(self, h):
        return self.kind.get(h) == 'guess'
    def save(self, path):
        with open(path, 'w', encoding='utf-8') as f:
            json.dump({f'{k:08x}': [v, self.kind[k]] for k, v in sorted(self.names.items())}, f, indent=0)
    @classmethod
    def load(cls, path):
        db = cls()
        with open(path, encoding='utf-8') as f:
            for k, (v, kind) in json.load(f).items():
                h = int(k, 16); db.names[h] = v; db.kind[h] = kind
        return db

# data files whose strings are real names (not random bytes): scripts, descriptors, configs.
# Localised string tables (.txt), credits (.cre) and word lists are deliberately skipped: their
# keys are hashes of key names, not of the text, so the text adds no names, only game dialogue.
NAME_BEARING = ('.ds', '.ddf', '.at', '.fev', '.csv', '.cnf')

def is_sentence(s):
    """Prose, not an identifier: dialogue and messages never name anything."""
    return s.count(' ') >= 3

def build(game_root, elf_path):
    db = HashDB()
    elf = open(elf_path, 'rb').read()
    # every printable run in the ELF: string literals, symbol names, file names
    for m in _ANYSTR.finditer(elf):
        db.add_name_and_parts(m.group().decode('latin1'))
    for p in glob.glob(os.path.join(game_root, '**', '*'), recursive=True):
        if os.path.isdir(p): continue
        rel = os.path.relpath(p, game_root).replace(os.sep, '/')
        db.add_name_and_parts(rel)
        ext = os.path.splitext(p)[1].lower()
        if ext in NAME_BEARING:
            for s in cstrings(open(p, 'rb').read(), 2):
                db.add_name_and_parts(s)
        elif ext == '.wii' and os.path.getsize(p) < 80 * 1024 * 1024:
            # binary containers: only NUL-terminated identifier-like strings of 4+ chars
            for s in cstrings(open(p, 'rb').read(), 4):
                if NAMEISH.match(s) and re.search('[A-Za-z]{2}', s):
                    db.add_name_and_parts(s)
    return db
