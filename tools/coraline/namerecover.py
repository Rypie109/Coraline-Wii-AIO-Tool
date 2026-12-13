"""Dictionary attack to recover script-defined names that only existed in the script source.

Targets are hashes the compiled scripts reference that no string on the disc explains.
Candidates: tokens from script-related names (script strings, descriptor/archetype strings,
animation names, file names and already-resolved script names) joined two at a time with '_'
or directly, then a single extension round from prefixes of resolved script names.

Every pass is calibrated against random decoy hashes of the same count: the decoy hit count is
the expected number of false matches. Passes whose estimated precision is below
`min_precision` are discarded. Accepted hits are stored as kind 'guess' with their pass name.
"""
import re, zlib, random, collections

def tokens_of(name):
    out = []
    for part in re.split(r'[^A-Za-z0-9]+', name):
        if not part: continue
        out.append(part.lower())
        for sub in re.findall(r'[A-Z]?[a-z]+|[A-Z]+(?![a-z])|\d+', part):
            out.append(sub.lower())
    return out

def build_vocab(names, max_tokens=3000):
    cnt = collections.Counter()
    for n in names:
        for t in tokens_of(n):
            if 2 <= len(t) <= 24: cnt[t] += 1
    vocab = [t for t, _ in cnt.most_common(max_tokens)]
    vocab += [str(i) for i in range(10)] + [f'{i:02d}' for i in range(1, 21)]
    return [t.encode() for t in dict.fromkeys(vocab)]

def _pass_pairs(vocab, targets, skip, seps):
    hits = {}
    for a in vocab:
        for sep in seps:
            st = zlib.crc32(a + sep)
            for b in vocab:
                h = zlib.crc32(b, st)
                if h in targets and h not in skip and h not in hits:
                    hits[h] = (a + sep + b).decode()
    return hits

def _pass_extend(prefixes, vocab, targets, skip):
    hits = {}
    for p in prefixes:
        st = zlib.crc32(p + b'_')
        for b in vocab:
            h = zlib.crc32(b, st)
            if h in targets and h not in skip and h not in hits:
                hits[h] = (p + b'_' + b).decode()
    return hits

def _prefixes(names):
    out = set()
    for n in names:
        n = n.lower()
        if '_' in n and re.match(r'^[a-z0-9_]+$', n) and len(n) <= 48:
            parts = n.split('_')
            for k in range(1, len(parts)):
                out.add('_'.join(parts[:k]).encode())
    return sorted(out)

def run(targets, known, seed_names, prefix_names, max_tokens=3000):
    vocab = build_vocab(seed_names, max_tokens)
    found = {}
    single = {zlib.crc32(t): t.decode() for t in vocab}
    p0 = {h: n for h, n in single.items() if h in targets and h not in known}
    found.update(p0)
    p1 = _pass_pairs(vocab, targets, set(known) | set(found), (b'_', b''))
    found.update(p1)
    p2 = _pass_extend(_prefixes(list(prefix_names) + list(p1.values())), vocab, targets, set(known) | set(found))
    return {'single': p0, 'pairs': p1, 'extend': p2}, len(vocab)

def attack(db, targets, seed_names, prefix_names, min_precision=0.85, log=print, seed=1):
    known = {h for h in targets if h in db.names}
    real_t = set(targets) - known
    rnd = random.Random(seed)
    decoys = set()
    while len(decoys) < len(real_t):
        h = rnd.getrandbits(32)
        if h not in db.names and h not in targets: decoys.add(h)
    real, nv = run(real_t, set(), seed_names, prefix_names)
    fake, _ = run(decoys, set(), seed_names, prefix_names)
    accepted = {}
    report = []
    for name in ('single', 'pairs', 'extend'):
        r, f = len(real[name]), len(fake[name])
        prec = 1.0 - (f / r) if r else 0.0
        ok = r > 0 and prec >= min_precision
        report.append((name, r, f, prec, ok))
        log(f'  pass {name:7s}: {r:5d} hits, {f:4d} decoy hits -> est. precision {prec:5.1%} {"kept" if ok else "dropped"}')
        if ok:
            for h, n in real[name].items():
                accepted[h] = n
    for h, n in accepted.items():
        db.add(n, 'guess')
    log(f'  vocabulary {nv} tokens, accepted {len(accepted)} guessed names')
    return accepted, report
