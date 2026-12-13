"""Decompiler for compiled Deimos scripts (.ds) -> structured, Lua-like pseudo-code.

Pipeline per function:
  1. basic blocks + register liveness (256 registers per frame)
  2. expression folding inside a block: a value is substituted into its single use when
     nothing between the definition and the use can change what it reads
  3. control-flow structuring: if / else / while / break / continue, goto as a fallback
  4. coverage check: every instruction must be emitted exactly once, otherwise the function
     is printed in flat goto form instead (never silently dropped)
"""
import struct
from .dscript import OPNAMES, BINOPS, s32, fmt_num, fmt_str

SIDE_EFFECT = {8, 9, 25, 26, 27, 28, 32, 33, 34}
JUMPS = {29, 30, 31}
ENDS = {33, 34}

def ins_uses_defs(ins):
    op = ins.op
    if op in (1, 22, 3, 4, 5, 7): return (), (ins.X8,)
    if op == 2: return (), (ins.A,)
    if op in (6, 15): return (ins.A,), (ins.X16,)
    if op == 8 or op == 34: return (ins.X8,), ()
    if op in BINOPS or op == 24: return (ins.A, ins.B), (ins.C,)
    if op == 23: return (ins.A,), (ins.X16,)
    if op == 25: return (ins.A, ins.X16), ()
    if op == 26: return (ins.A, ins.B, ins.C), ()
    if op == 27: return (ins.B,), (ins.A, ins.C)
    if op == 28: return (ins.A,), (ins.A, ins.X16)
    if op in (30, 31): return (ins.A,), ()
    if op == 32:
        uses = (ins.A,) + tuple(range(ins.B, ins.B + ins.C))
        ret = s32(ins.ext[0])
        return uses, ((ret,) if ret >= 0 else ())
    return (), ()

INF = 1 << 30

class Expr:
    """A folded value. Event times (instruction indices) of the memory reads and calls inside it
    let the decompiler detect when printing operands left-to-right would misstate the order."""
    __slots__ = ('text', 'atomic', 'regs', 'mem', 'call', 'fe', 'le', 'fc', 'lc')
    def __init__(self, text, atomic=True, regs=(), mem=False, call=False, parts=(), read_at=None, call_at=None):
        self.text, self.atomic, self.regs, self.mem, self.call = text, atomic, frozenset(regs), mem, call
        fe, le, fc, lc = INF, -1, INF, -1
        for p in parts:
            fe, le, fc, lc = min(fe, p.fe), max(le, p.le), min(fc, p.fc), max(lc, p.lc)
        if read_at is not None: fe, le = min(fe, read_at), max(le, read_at)
        if call_at is not None:
            fe, le, fc, lc = min(fe, call_at), max(le, call_at), min(fc, call_at), max(lc, call_at)
        self.fe, self.le, self.fc, self.lc = fe, le, fc, lc
    def paren(self):
        return self.text if self.atomic else f'({self.text})'

def order_inverted(ops):
    """True if printing ops left-to-right would show a read or call before a call it followed."""
    for i in range(len(ops)):
        for j in range(i + 1, len(ops)):
            if ops[i].le > ops[j].fc or ops[i].lc > ops[j].fe:
                return True
    return False

class FunctionDecompiler:
    def __init__(self, fn, namer):
        self.fn, self.nm = fn, namer
        self.I = fn.ins
        self.pc2i = {ins.pc: k for k, ins in enumerate(self.I)}
        self.n = len(self.I)
        self.guesses = set()

    # ---------------------------------------------------------------- naming
    def reg(self, r):
        return f'p{r}' if r < self.fn.nparams else f'r{r}'
    def gname(self, h):
        if self.nm.db and self.nm.db.is_guess(h): self.guesses.add(self.nm.raw(h))
        return self.nm.ident(h, 'g')
    def fname(self, h):
        if self.nm.db and self.nm.db.is_guess(h): self.guesses.add(self.nm.raw(h))
        return self.nm.ident(h, 'f')
    def target(self, ins):
        pc = ins.X8 if ins.op == 29 else ins.X16
        return self.pc2i.get(pc, self.n)

    # ---------------------------------------------------------------- CFG + liveness
    def build_blocks(self):
        lead = {0}
        for k, ins in enumerate(self.I):
            if ins.op in JUMPS:
                lead.add(self.target(ins)); lead.add(k + 1)
            elif ins.op in ENDS:
                lead.add(k + 1)
        lead = sorted(x for x in lead if x < self.n)
        self.blocks = []
        self.block_of = [0] * self.n
        for bi, s in enumerate(lead):
            e = lead[bi + 1] if bi + 1 < len(lead) else self.n
            self.blocks.append((s, e))
            for k in range(s, e): self.block_of[k] = bi
        nb = len(self.blocks)
        self.succ = [[] for _ in range(nb)]
        for bi, (s, e) in enumerate(self.blocks):
            last = self.I[e - 1]
            if last.op == 29:
                t = self.target(last)
                if t < self.n: self.succ[bi].append(self.block_of[t])
            elif last.op in (30, 31):
                t = self.target(last)
                if t < self.n: self.succ[bi].append(self.block_of[t])
                if e < self.n: self.succ[bi].append(bi + 1)
            elif last.op in ENDS:
                pass
            elif e < self.n:
                self.succ[bi].append(bi + 1)
        # liveness: use = read before written in block, defs = written
        use = []; dfs = []
        for s, e in self.blocks:
            u, d = set(), set()
            for k in range(s, e):
                us, ds = ins_uses_defs(self.I[k])
                for r in us:
                    if r not in d: u.add(r)
                d.update(ds)
                if self.I[k].op == 32:
                    d.update(range(self.I[k].B, 256))   # callee frame clobbers r >= base
            use.append(u); dfs.append(d)
        live_in = [set() for _ in range(nb)]; live_out = [set() for _ in range(nb)]
        changed = True
        while changed:
            changed = False
            for bi in reversed(range(nb)):
                out = set()
                for sb in self.succ[bi]: out |= live_in[sb]
                inn = use[bi] | (out - dfs[bi])
                if out != live_out[bi] or inn != live_in[bi]:
                    live_out[bi], live_in[bi] = out, inn; changed = True
        self.live_out = live_out

    def use_counts(self):
        """For each instruction's def of register r: number of uses before r is redefined in the
        same block; None if the value can escape the block (live-out) or is used past a call."""
        self.uses_of_def = {}
        for bi, (s, e) in enumerate(self.blocks):
            for k in range(s, e):
                _, ds = ins_uses_defs(self.I[k])
                for r in ds:
                    cnt, escaped = 0, True
                    for m in range(k + 1, e):
                        us, ds2 = ins_uses_defs(self.I[m])
                        cnt += sum(1 for x in us if x == r)
                        if r in ds2 or (self.I[m].op == 32 and r >= self.I[m].B and r not in us):
                            escaped = False; break
                        if self.I[m].op == 32 and r >= self.I[m].B:
                            escaped = False; break
                    if escaped and r in self.live_out[bi]:
                        self.uses_of_def[(k, r)] = None
                    else:
                        self.uses_of_def[(k, r)] = cnt

    # ---------------------------------------------------------------- statements
    def gen_statements(self):
        self.stmts = [[] for _ in range(self.n)]
        self.cond = [None] * self.n
        for bi, (s, e) in enumerate(self.blocks):
            pending = {}
            def flush(pred, at):
                for r in [r for r, ex in pending.items() if pred(ex)]:
                    self.stmts[at].append(f'{self.reg(r)} = {pending.pop(r).text}')
            for k in range(s, e):
                ins = self.I[k]; op = ins.op
                us, ds = ins_uses_defs(ins)
                vals = {}
                for r in us:
                    if r in vals: continue
                    if r in pending: vals[r] = pending.pop(r)
                    else: vals[r] = Expr(self.reg(r), True, (r,))
                V = lambda r: vals[r]
                if op in SIDE_EFFECT or op in JUMPS:
                    flush(lambda ex: ex.mem or ex.call, k)
                def ordered(regs):
                    """Operands in printed order; if that order would misstate evaluation order,
                    put them into their registers first, in the order they were evaluated."""
                    exs = [vals[r] for r in regs]
                    if order_inverted(exs):
                        for r in sorted(dict.fromkeys(regs), key=lambda r: vals[r].fe):
                            ex = vals[r]
                            if ex.text != self.reg(r):
                                self.stmts[k].append(f'{self.reg(r)} = {ex.text}')
                                vals[r] = Expr(self.reg(r), True, (r,))
                        exs = [vals[r] for r in regs]
                    return exs
                def combine(text, atomic, parts, read_at=None, call_at=None):
                    regs = set().union(*[p.regs for p in parts]) if parts else set()
                    return Expr(text, atomic, regs, any(p.mem for p in parts) or read_at is not None,
                                any(p.call for p in parts) or call_at is not None, parts, read_at, call_at)
                expr = None; stmt = None
                if op == 1: expr = Expr('nil')
                elif op == 22: expr = Expr('{}')
                elif op == 2: expr = Expr('true' if ins.X16 else 'false')
                elif op == 3: expr = Expr(fmt_num(struct.unpack('>f', struct.pack('>I', ins.ext[0]))[0]))
                elif op == 4: expr = Expr(fmt_str(ins.ext[0]))
                elif op == 5: expr = Expr(self.nm.hashconst(ins.ext[0]))
                elif op == 6: expr = V(ins.A)
                elif op == 7: expr = combine(self.gname(ins.ext[0]), True, (), read_at=k)
                elif op == 8: stmt = f'{self.gname(ins.ext[0])} = {V(ins.X8).text}'
                elif op == 9: stmt = f'{self.gname(ins.ext[1])} = {self.gname(ins.ext[0])}'
                elif op in BINOPS:
                    a, b = ordered([ins.A, ins.B])
                    expr = combine(f'{a.paren()} {BINOPS[op]} {b.paren()}', False, (a, b))
                elif op == 15:
                    a = V(ins.A); expr = combine(f'not {a.paren()}', False, (a,))
                elif op == 23:
                    a = V(ins.A); expr = combine(f'{a.paren()}.{self.fname(ins.ext[0])}', True, (a,), read_at=k)
                elif op == 24:
                    a, b = ordered([ins.A, ins.B]); expr = combine(f'{a.paren()}[{b.text}]', True, (a, b), read_at=k)
                elif op == 25:
                    a, v = ordered([ins.A, ins.X16]); stmt = f'{a.paren()}.{self.fname(ins.ext[0])} = {v.text}'
                elif op == 26:
                    a, b, c = ordered([ins.A, ins.B, ins.C]); stmt = f'{a.paren()}[{b.text}] = {c.text}'
                elif op == 27:   # emitted after the clobber flush below, like every other statement
                    stmt = (f'{self.reg(ins.A)} = iterate({V(ins.B).text})\n'
                            f'{self.reg(ins.C)} = next({self.reg(ins.A)})')
                elif op == 28: stmt = f'{self.reg(ins.X16)} = next({V(ins.A).text})'
                elif op in (30, 31): self.cond[k] = V(ins.A)
                elif op == 32:
                    argx = ordered(list(range(ins.B, ins.B + ins.C)))
                    f = V(ins.A)   # callee is printed first although it is fetched last (see header)
                    expr = combine(f'{f.paren()}({", ".join(a.text for a in argx)})', True, [f] + argx, call_at=k)
                elif op == 33: stmt = 'return'
                elif op == 34: stmt = f'return {V(ins.X8).text}'
                # registers this instruction overwrites: flush pending reads of them first
                clob = set(ds)
                if op == 32: clob |= set(range(ins.B, 256))
                if clob:
                    flush(lambda ex: bool(ex.regs & clob), k)
                if stmt is not None:
                    self.stmts[k].extend(stmt.split('\n'))
                if expr is not None:
                    r = ds[0] if ds else None
                    if r is None:   # call whose result is discarded
                        self.stmts[k].append(expr.text)
                        continue
                    n_use = self.uses_of_def.get((k, r))
                    if n_use == 0 and not expr.call:
                        continue                      # dead pure value (compiler artefact)
                    if n_use == 0 and expr.call:
                        self.stmts[k].append(expr.text); continue
                    if n_use == 1:
                        pending[r] = expr
                    else:
                        self.stmts[k].append(f'{self.reg(r)} = {expr.text}')
            for r in list(pending):   # should not happen; never lose code
                self.stmts[e - 1].append(f'{self.reg(r)} = {pending.pop(r).text}')

    # ---------------------------------------------------------------- structuring
    def structure(self):
        I = self.I
        self.loop_end = {}
        for k, ins in enumerate(I):
            if ins.op == 29:
                t = self.target(ins)
                if t <= k: self.loop_end[t] = max(self.loop_end.get(t, -1), k)
        self.jtargets = {self.target(ins) for ins in I if ins.op in JUMPS}
        self.labels = set(); self.emitted = [0] * self.n
        for _ in range(2):
            self.emitted = [0] * self.n
            out = self.region(0, self.n, [], 1)
        return out

    def ctext(self, k, negate):
        c = self.cond[k]
        if c is None: return 'true'
        if negate:
            t = c.text
            return t[4:] if t.startswith('not ') and c.atomic is False and t[4:].strip() else f'not {c.paren()}'
        return c.text

    def region(self, lo, hi, loops, ind):
        I = self.I; out = []; pad = '  ' * ind
        k = lo
        while k < hi:
            if k in self.labels: out.append(f'{"  " * max(ind - 1, 0)}::L{I[k].pc}::')
            if k in self.loop_end and self.loop_end[k] < hi and not (loops and loops[-1][0] == k):
                j = self.loop_end[k]
                ctx = loops + [(k, j + 1)]
                head = k
                # beautify: leading condition test that exits the loop
                cond = None
                m = k
                while m < j and not self.stmts[m] and I[m].op not in JUMPS and I[m].op not in ENDS \
                        and (m == k or m not in self.jtargets):
                    m += 1
                if m < j and not self.stmts[m] and I[m].op in (30, 31) and self.target(I[m]) == j + 1 \
                        and (m == k or m not in self.jtargets):
                    cond = self.ctext(m, negate=(I[m].op == 30))
                    for x in range(k, m + 1): self.emitted[x] += 1
                    head = m + 1
                out.append(f'{pad}while {cond or "true"} do')
                out += self.region(head, j, ctx, ind + 1)
                self.emitted[j] += 1
                out.append(f'{pad}end')
                k = j + 1
                continue
            ins = I[k]
            for s in self.stmts[k]: out.append(pad + s)
            self.emitted[k] += 1
            if ins.op in (30, 31):
                t = self.target(ins)
                if loops and t == loops[-1][1]:
                    out.append(f'{pad}if {self.ctext(k, negate=(ins.op == 31))} then break end')
                elif loops and t == loops[-1][0]:
                    out.append(f'{pad}if {self.ctext(k, negate=(ins.op == 31))} then continue end')
                elif k < t <= hi:
                    last = I[t - 1]
                    lt = self.target(last) if last.op == 29 else None
                    exits = {x for lp in loops for x in lp}
                    if lt is not None and t < lt <= hi and lt not in exits and t - 1 > k:
                        out.append(f'{pad}if {self.ctext(k, negate=(ins.op == 30))} then')
                        out += self.region(k + 1, t - 1, loops, ind + 1)
                        self.emitted[t - 1] += 1
                        out.append(f'{pad}else')
                        out += self.region(t, lt, loops, ind + 1)
                        out.append(f'{pad}end')
                        k = lt; continue
                    out.append(f'{pad}if {self.ctext(k, negate=(ins.op == 30))} then')
                    out += self.region(k + 1, t, loops, ind + 1)
                    out.append(f'{pad}end')
                    k = t; continue
                else:
                    self.labels.add(t)
                    out.append(f'{pad}if {self.ctext(k, negate=(ins.op == 31))} then goto L{I[t].pc if t < self.n else "end"} end')
            elif ins.op == 29:
                t = self.target(ins)
                if loops and t == loops[-1][1]: out.append(f'{pad}break')
                elif loops and t == loops[-1][0]: out.append(f'{pad}continue')
                elif t == self.n: out.append(f'{pad}goto Lend')
                else:
                    self.labels.add(t); out.append(f'{pad}goto L{I[t].pc}')
            k += 1
        return out

    def flat(self):
        out = []
        targets = {self.target(i) for i in self.I if i.op in JUMPS}
        for k, ins in enumerate(self.I):
            if k in targets: out.append(f'::L{ins.pc}::')
            for s in self.stmts[k]: out.append('  ' + s)
            if ins.op in (30, 31):
                t = self.target(ins)
                out.append(f'  if {self.ctext(k, negate=(ins.op == 31))} then goto L{self.I[t].pc if t < self.n else "end"} end')
            elif ins.op == 29:
                t = self.target(ins)
                out.append(f'  goto L{self.I[t].pc if t < self.n else "end"}')
        return out

    def decompile(self):
        self.build_blocks(); self.use_counts(); self.gen_statements()
        body = self.structure()
        structured = all(c == 1 for c in self.emitted)
        if not structured:
            body = self.flat()
        params = ', '.join(self.reg(r) for r in range(self.fn.nparams))
        name = self.nm.ident(self.fn.name_hash, 'fn')
        if self.nm.db and self.nm.db.is_guess(self.fn.name_hash): self.guesses.add(name)
        head = [f'function {name}({params})']
        return head + body + ['end'], structured

def decompile_script(script, namer, title=''):
    out = [f'-- {title}', f'-- {len(script.funcs)} functions. Decompiled from compiled Deimos bytecode.',
           '-- pN = parameter N, rN = register. H"name" / H#xxxxxxxx = Crc32 hash constant.',
           '-- g_/f_/fn_xxxxxxxx = global / field / function whose name was not recovered.',
           '-- Evaluation order: arguments run left to right before the function value is looked up;',
           '-- f(x) is printed callee-first for readability. Other operands print in their real order.']
    body = []; guesses = set(); flat = 0
    for fn in script.funcs:
        d = FunctionDecompiler(fn, namer)
        lines, ok = d.decompile()
        flat += 0 if ok else 1
        guesses |= d.guesses
        body.append(''); body += lines
    if guesses:
        out.append('-- Names recovered by dictionary attack (CRC match, unverified): ' + ', '.join(sorted(guesses)))
    if flat:
        out.append(f'-- {flat} function(s) kept in flat goto form (control flow did not structure cleanly)')
    return '\n'.join(out + body) + '\n', flat
