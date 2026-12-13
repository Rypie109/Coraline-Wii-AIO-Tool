"""Coraline (Wii) debug mod: the developers' leftover Debug button with a working level select, plus a
"Play As" character switcher in the pause menu.

What is on the disc: global/scripts/debug.ds holds the developers' "Debug" menu (a "Debug" button on the
main menu that opens "Level Select" and "Save Game Debug"). Retail never loads that script, and the main
menu's hook that adds the button (function d28d11b2 in globals.ds) was replaced with an empty function.
The level select also calls world.doselectworld(), which the retail executable no longer registers.

This tool builds a new globals.ds that:
  * puts the developers' Debug button back on the main menu; it opens a level select that lists the 11
    worlds and starts the one you pick with world.setalternatestart(<mission>) + world.donewgame(true).
    The title's new-game state looks the mission name up in the world list (UpdateStateTitleEndToNewGame)
    and "re-visit" (true) keeps the game progress,
  * adds "Play As" to the pause menu: the player is switched to another character with
    person:switchcharacter(), the call the game uses for Coraline's outfits. The engine builds the new body
    from the skeleton already loaded for the level (Character::Character -> DB_GetBones), so a character
    the level does not hold would crash; the menu therefore lists, per level, only the characters whose
    mesh, skin and skeleton that level holds (worked out here from the disc). The player keeps its own
    animation table (PersonSim passes it to the new Character), so everyone moves with Coraline's
    animations, matched to their bones by bone type,
  * draws its menus like the game's pause menu (selected line white and larger, arrow cursor, no bars).
and patches main.dol so another body can carry Coraline's items: the player keeps its item containers
(bag, slingshot, hair piece...), which the engine pins to skeleton markers that only Coraline's skeleton
has. A missing marker gives a null matrix that PersonSim::UpdateContainers / Update / Beam / ... feed
straight into PSMTX44Concat (an unhandled exception on hardware and in Dolphin). Every such "marker not
found -> null" instruction now calls a 3-instruction stub that returns hkTransformIdentity instead, so the
item sits at the character's origin. The stubs overwrite SplinePathComponent::PrintConnections, a debug
print function nothing references. Paths where retail checks the null (2 of them) are left alone, and
retail characters always have their markers, so normal play is unchanged.

usage:
  python -I make_debug_mod.py GAME [--out DIR] [--folder DEST] [--wbfs FILE] [--riivolution DIR]

  GAME            the extracted disc (the folder with sys/ and files/, or files/ itself)
  --out DIR       write just the patched files (files/global/scripts/globals.ds, sys/main.dol) under DIR
  --folder DEST   make a complete patched copy of the extracted disc at DEST (hard links, so it takes
                  almost no extra space; only globals.ds and main.dol are new). Dolphin boots DEST/sys/main.dol.
  --wbfs FILE     also build a WBFS image from that folder with Wiimms ISO Tools (wit)
  --riivolution DIR  write a Riivolution patch (DIR/riivolution/*.xml + DIR/coraline_debug/...) for
                  Dolphin's "Start with Riivolution Patches" or a Wii with Riivolution - no repack needed
"""
import os, sys, struct, shutil, argparse, subprocess
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from coraline.dscript import Script, MAGIC, decode
from coraline.hashes import crc

# the 11 playable worlds, in game order: mission name (what setalternatestart matches against the world
# list) and the world's label in the string table
WORLDS = [('d1nw', 0xa3864d03), ('d1ow', 0xbf4c1e8e), ('d2dw', 0xc82a80c9), ('d2nw', 0xdfe768d8),
          ('d2ow', 0x02867240), ('d3dw', 0x15bc594c), ('d3nw', 0x42e889ae), ('d3ow', 0xdf10abc5),
          ('d4dw', 0x68cf5f14), ('d4nw', 0x2725236e), ('d4ow', 0xa263ad9d)]
# (universe.ddf also lists a 12th world whose level is "test"; it is not on the disc, so it is left out)

# Play As: (menu label, character descriptor in char.ddf). Each level's menu keeps only the ones it holds.
PLAY_AS = [
    ('Coraline', [('Outfit 1', 'character_player'), ('Outfit 2', 'character_player_02'),
                  ('Outfit 3', 'character_player_03'), ('Outfit 4', 'character_player_04'),
                  ('Outfit 5', 'character_player_05')]),
    ('Real World', [('Mother', 'character_mother'), ('Father', 'character_father'), ('Wybie', 'character_wybie'),
                    ('Mr. Bobinski', 'character_mrbobinski'), ('Miss Spink', 'character_spink'),
                    ('Miss Forcible', 'character_forcible'), ('Valdo', 'character_valdo')]),
    ('Other World', [('Other Mother', 'character_other_mother'), ('Other Mother 2', 'character_other_mother_02'),
                     ('The Beldam', 'character_evil_other_mother'), ('Beldam Hand', 'character_other_mother_hand'),
                     ('Other Father', 'character_other_father'), ('Other Father 2', 'character_other_father_02'),
                     ('Other Wybie', 'character_other_wybie'), ('Other Spink', 'character_other_spink'),
                     ('Other Forcible', 'character_other_forcible'), ('Other Bobinski', 'character_other_bobinski'),
                     ('Floppy Bobinski', 'character_floppy_bobinski'), ('Ghost Girl', 'character_ghostgirl_01'),
                     ('Ghost Girl 2', 'character_ghostgirl_02'), ('Ghost Boy', 'character_ghostboy_01')]),
    ('Creatures', [('Cat', 'character_cat'), ('Dog', 'character_dog'), ('Rat', 'character_rat'),
                   ('Mouse', 'character_mouse'), ('Dogbat', 'character_dogbat'), ('Porcupine', 'character_porcupine'),
                   ('Snapdragon', 'character_snapdragon'), ('Spider', 'character_spider')]),
]
H = {n: crc(n) for n in (
    'world', 'setalternatestart', 'donewgame', 'switchmenu', 'debug_exit', 'debug_cb', 'header', 'Overlay',
    'addusertext', 'pushfunction', 'menuupdate', 'remove', 'setscale', 'setalpha', 'text', 'xpos', 'ypos',
    'Options', 'numoptions', 'Screen', 'playermgr', 'player', 'person', 'switchcharacter', 'missionmgr',
    'getcurrentmission', 'getname', 'createtimer')}
G_PLAYAS = crc('dbg_playas_char')                  # global: the character picked in Play As

# main.dol: marker-not-found sites (addr, register that gets the null) in PersonSim::Create, Update,
# UpdateContainers, DoItemEquip, Beam, DSetHand, SetWeapon and StateThrow. Found with IDA: the instruction
# right after each marker search loop (bdnz over "lbz rN, 0x1D(marker)") when it is "li rX, 0" and the
# value is used without a null check.
MARKER_SITES = [(a, 3) for a in (
    0x80034968, 0x80034A4C, 0x80034B20, 0x80034BF4,                                  # Create
    0x80035D18, 0x80035E00, 0x80036E54, 0x80036F54, 0x8003753C,                      # Update
    0x80037DE0, 0x80037E84, 0x80037F54, 0x8003801C, 0x800380E4, 0x8003821C,          # UpdateContainers
    0x800382E4, 0x800383AC, 0x80038478,
    0x800397B4,                                                                      # DoItemEquip
    0x8003BD10, 0x8003BDD8, 0x8003C0F4, 0x8003C1AC, 0x8003C280, 0x8003C34C,          # Beam
    0x8003C418, 0x8003C534, 0x8003C600, 0x8003C6CC,
    0x8003FE70, 0x8003FF14, 0x80040134, 0x800401D8,                                  # DSetHand
    0x80040AA8, 0x80040B54, 0x80040BEC, 0x80040C84, 0x80040D1C,                      # SetWeapon
    0x80049DC0)] + [(0x80037D48, 0), (0x8003C048, 0)]                                # StateThrow; r0 sites
CAVE = 0x801FC54C            # SplinePathComponent::PrintConnections (616 bytes, unreferenced debug print)
CAVE_HEAD = 0x9421FF70       # its first instruction in retail (stwu r1, -0x90(r1))
IDENTITY = 0x803ABD20        # hkTransformIdentity (4x4 identity, constant)
LI_ZERO = {3: 0x38600000, 0: 0x38000000}
# Slingshot aim on other skeletons: PlayerMgr::UpdateInternal resets the aim bend on bone *index* 33 (a spine
# bone on Coraline). Smaller skeletons (mouse: 33 bones) have no bone 33, and AnimTreeBoneManipulator::
# CalcBones then walks garbage parent links forever. Reset on bone 0 instead (= manipulator off, which is
# what a weight-0 reset does). CameraAim::SetBoneIndex looks the aim bone up by type but keeps the old
# index when the type is missing; a stub clears it first so a missing type means bone 0.
AIM_RESET_SITES = (0x8006B7A0, 0x8006B890)      # li r4, 33 -> li r4, 0
SETBONEINDEX_STORE = 0x8007C0C4                 # stw r4, 0x68(r3) -> bl stub (store, then clear 0x6C)
F_HOOK = 0xd28d11b2          # main menu: "add the debug button" (empty in retail globals.ds)
F_PAUSE_BUILD = 0xb0b13294  # pause menu: builds its options once its textures are ready
F_ADDOPTION, F_HIDEMENU, F_CLOSEALL = 0x619ed2b5, 0xceea64cd, 0xaba42055
F_CURSOR, F_MOVECURSOR, F_REFRESH = 0xf2f48cd3, 0x0bfb9635, 0xb08bf93e   # pause-menu style helpers
F_RESUME, F_SWITCHDONE = 0xbe19a495, 0xed48c447   # close the pause menu; outfit-change "done" callback
MENU, LEVEL = 0x65bc032d, 0x3992dc5f                 # menu stack table and its depth
TXT_DEBUG, LAYOUT_FIXED, LAYOUT_PAUSE = 0x61f36d5a, 0x27cd16d2, 0x349eea0f
ALIGN, BUTTON_CB, CURSOR_TEX, HEADER_ALIGN = 0x35d3b237, 0x0abb4637, 0xc6ebb186, 0x66d24070
TEAL, GREY, HEADER_RGB = (0.286, 0.643, 0.643), (0.35, 0.35, 0.35), (0.659, 0.309, 0.569)


def f2w(x): return struct.unpack('>I', struct.pack('>f', x))[0]


class Asm:
    """Deimos VM code (encodings in coraline/dscript.py). Calls load their arguments from r40 up and the
    function into r39, so anything kept across a call must live below r37."""
    BASE, FN, RET = 40, 39, 37

    def __init__(self):
        self.w = []
    # ---- single instructions
    def nil(self, r): self.w.append(1 | r << 8)
    def bool(self, r, v): self.w.append(2 | r << 8 | (1 if v else 0) << 16)
    def num(self, r, x): self.w += [3 | r << 8, f2w(x)]
    def str(self, r, s):
        b = s.encode('latin1') + b'\0'; b += b'\0' * (-len(b) % 4)
        self.w += [4 | r << 8] + list(struct.unpack(f'>{len(b) // 4}I', b))
    def hash(self, r, h): self.w += [5 | r << 8, h]
    def move(self, dst, src): self.w.append(6 | src << 8 | dst << 16)
    def gget(self, r, h): self.w += [7 | r << 8, h]
    def fget(self, dst, tbl, h): self.w += [23 | tbl << 8 | dst << 16, h]
    def fset(self, tbl, h, src): self.w += [25 | tbl << 8 | src << 16, h]
    def gset(self, r, h): self.w += [8 | r << 8, h]
    def iget(self, dst, tbl, key): self.w.append(24 | tbl << 8 | key << 16 | dst << 24)
    def eq(self, dst, a, b): self.w.append(16 | a << 8 | b << 16 | dst << 24)
    def jmpifnot(self, r):
        """Jump if r is false; returns a handle for label() (targets are absolute word indexes)."""
        self.w.append(31 | r << 8); return len(self.w) - 1
    def label(self, at):
        self.w[at] = (self.w[at] & 0xFFFF) | len(self.w) << 16
    def call(self, fn, base, nargs, ret): self.w += [32 | fn << 8 | base << 16 | nargs << 24, ret]
    def ret(self): self.w.append(33)
    # ---- helpers
    def load(self, r, v):
        """v: number, str (literal), bool, None, ('h', hash), ('g', global hash) or ('r', register)."""
        if v is None: self.nil(r)
        elif isinstance(v, bool): self.bool(r, v)
        elif isinstance(v, (int, float)): self.num(r, float(v))
        elif isinstance(v, str): self.str(r, v)
        elif v[0] == 'h': self.hash(r, v[1])
        elif v[0] == 'g': self.gget(r, v[1])
        elif v[0] == 'r': self.move(r, v[1])
        else: raise ValueError(v)
    def callg(self, fn, args=(), ret=None):
        for i, v in enumerate(args): self.load(self.BASE + i, v)
        self.gget(self.FN, fn); self.call(self.FN, self.BASE, len(args), self.RET if ret is None else ret)
    def callm(self, obj, field, args=(), ret=None):
        """obj.field(obj, args...) with obj in a register below r37."""
        self.move(self.BASE, obj)
        for i, v in enumerate(args): self.load(self.BASE + 1 + i, v)
        self.fget(self.FN, obj, field); self.call(self.FN, self.BASE, 1 + len(args), self.RET if ret is None else ret)
    def menu(self, r):                                    # r = g_65bc032d[g_3992dc5f]
        self.gget(30, MENU); self.gget(31, LEVEL); self.iget(r, 30, 31)

    # ---- menu building, following the game's own menu functions in globals.ds
    def begin_menu(self, exit_fn):
        self.callg(F_HIDEMENU); self.callg(H['switchmenu'], [('g', exit_fn)])
        self.menu(10); self.num(11, 6); self.fset(10, H['Screen'], 11)     # pause-menu look and input
    def header(self, label):
        self.gget(20, H['Overlay'])
        self.callm(20, H['addusertext'], [0.2, 0.8, 4, label, 0.8, 24, ('h', HEADER_ALIGN)] + list(HEADER_RGB)
                   + [1, True, ('h', H['header'])], ret=11)
        self.menu(10); self.fset(10, H['text'], 11)
    def option(self, label, x, y, cb, scale, bw, bh, layout=LAYOUT_FIXED, rgb=TEAL):
        """Adds one line with g_619ed2b5. A str label replaces the line's text with that literal text."""
        text = label if isinstance(label, int) else TXT_DEBUG
        self.callg(F_ADDOPTION, [('h', layout), x, y, ('h', text)] + list(rgb) +
                   [4, ('h', ALIGN), ('h', H['header']), ('g', cb), scale, scale, bw, bh, ('h', BUTTON_CB)])
        if isinstance(label, int):
            return
        self.menu(10); self.fget(11, 10, H['Options']); self.fget(12, 10, H['numoptions'])
        self.iget(13, 11, 12)                                               # r13 = the new line
        self.fget(14, 13, H['text']); self.callm(14, H['remove'])
        self.fget(15, 13, H['xpos']); self.fget(16, 13, H['ypos'])          # after any auto layout
        self.gget(20, H['Overlay'])
        self.callm(20, H['addusertext'], [('r', 15), ('r', 16), 4, label, 1, 24, ('h', ALIGN)] + list(rgb)
                   + [1, True, ('h', H['header'])], ret=14)
        self.fset(13, H['text'], 14)
        self.callm(14, H['setscale'], [scale, scale])
    def end_menu(self, first_y, cursor=True):
        if cursor:
            self.callg(F_CURSOR, [('h', CURSOR_TEX), 0.18, 0, 0.06, 0.07, 1])
            self.callg(F_MOVECURSOR, [first_y - 0.035])
        self.callg(F_REFRESH)
        self.gget(20, H['Overlay']); self.callm(20, H['pushfunction'], [('g', H['menuupdate'])])
        self.ret()


def column(n, top=0.70, bottom=0.18, max_step=0.06):
    step = min(max_step, (top - bottom) / max(1, n - 1))
    return [top - i * step for i in range(n)], step


def build_globals(game_files):
    sdir = os.path.join(game_files, 'global', 'scripts')
    glob_raw = open(os.path.join(sdir, 'globals.ds'), 'rb').read()
    g, d = Script(glob_raw), Script(open(os.path.join(sdir, 'debug.ds'), 'rb').read())
    dbg = {f.name_hash: f for f in d.funcs}
    if H['debug_exit'] not in dbg:
        raise SystemExit('debug.ds does not have the expected functions; is this the same game?')
    funcs = {f.name_hash: f for f in g.funcs}
    hook = funcs.get(F_HOOK)
    if hook is None or len(hook.code) != 1:
        raise SystemExit('globals.ds is not the retail version (the debug hook is not the empty stub); already patched?')

    new = {H['debug_exit']: dbg[H['debug_exit']].code}       # destroymenu(): back to the previous menu
    L_LEVELS, L_PLAYAS, L_PAUSEADD = crc('dbg_levels'), crc('dbg_playas'), crc('dbg_pause_add')
    L_APPLY = crc('dbg_pa_apply')

    # main menu: the developers' Debug button (their position, in the menu's colours) -> level select
    a = Asm()
    a.option(TXT_DEBUG, 0.42, 0.22, L_LEVELS, 0.7, 0.2, 0.06)   # left of the hint so it fits when selected
    a.menu(10); a.fget(11, 10, H['Options']); a.fget(12, 10, H['numoptions']); a.iget(13, 11, 12)
    a.fget(14, 13, 0xc998d834)                                              # its highlight bar: keep hidden
    a.callm(14, H['setalpha'], [0]); a.ret()
    new[F_HOOK] = a.w

    # level select (main menu only: the engine starts a new game only from the title screen)
    a = Asm(); a.begin_menu(H['debug_exit']); a.header('Level Select')
    ys, step = column(len(WORLDS) + 1)
    for (name, label), y in zip(WORLDS, ys):
        a.option(label, 0.25, y, crc('debug_ls_' + name), 0.62, 0.5, step)
    a.option('Gallery (Test Level)', 0.25, ys[-1], crc('debug_ls_test'), 0.62, 0.5, step)
    a.end_menu(ys[0]); new[L_LEVELS] = a.w
    for name, label in WORLDS + [('test', 0)]:                # start that world in re-visit mode
        a = Asm(); a.gget(20, H['world'])
        a.callm(20, H['setalternatestart'], [('h', crc(name))])
        a.callm(20, H['donewgame'], [True])
        a.callg(F_CLOSEALL); a.ret()
        new[crc('debug_ls_' + name)] = a.w

    # pause menu: "Play As" -> (this level's) group -> character
    a = Asm(); a.option('Play As', 0.25, 0, L_PLAYAS, 0.8, 0.35, 0.06, LAYOUT_PAUSE, GREY); a.ret()
    new[L_PAUSEADD] = a.w
    held = level_characters(game_files)
    held['test'] = {src for _, lst in PLAY_AS for _, src in lst}     # the gallery level holds everyone
    codes = [c for c, _ in WORLDS] + ['test']
    a = Asm()                                                 # pick the menu for the current mission
    a.gget(20, H['missionmgr']); a.callm(20, H['getcurrentmission'], ret=21)
    a.callm(21, H['getname'], ret=22)
    for code in codes:
        a.hash(23, crc(code)); a.eq(24, 22, 23); j = a.jmpifnot(24)
        a.callg(crc(f'dbg_pa_{code}')); a.ret()
        a.label(j)
    a.ret()
    new[L_PLAYAS] = a.w
    used = set()
    gallery_ops = [('Next Animation', 'gal_next_anim'), ('Previous Animation', 'gal_prev_anim'),
                   ('Next Page', 'gal_next_page'), ('Previous Page', 'gal_prev_page')]
    for code in codes:
        groups = [(gi, glabel, [(cl, src) for cl, src in chars if src in held[code]])
                  for gi, (glabel, chars) in enumerate(PLAY_AS)]
        groups = [g for g in groups if g[2]]
        ops = gallery_ops if code == 'test' else []
        a = Asm(); a.begin_menu(H['debug_exit']); a.header('Gallery' if ops else 'Play As')
        ys, step = column(len(ops) + len(groups), max_step=0.09)
        for (olabel, ofn), y in zip(ops, ys):
            a.option(olabel, 0.25, y, crc('dbg_' + ofn), 0.7, 0.5, step)
        for (gi, glabel, _), y in zip(groups, ys[len(ops):]):
            a.option(('Play As ' + glabel) if ops else glabel, 0.25, y, crc(f'dbg_pa_{code}_g{gi}'),
                     0.7 if ops else 0.8, 0.5, step)
        a.end_menu(ys[0]); new[crc(f'dbg_pa_{code}')] = a.w
        for gi, glabel, chars in groups:
            a = Asm(); a.begin_menu(H['debug_exit']); a.header(glabel)
            ys, step = column(len(chars), max_step=0.07)
            scale = 0.7 if step >= 0.05 else 0.6
            for (clabel, src), y in zip(chars, ys):
                a.option(clabel, 0.25, y, crc('dbg_pa_' + src), scale, 0.5, step)
                used.add(src)
            a.end_menu(ys[0]); new[crc(f'dbg_pa_{code}_g{gi}')] = a.w
    for src in sorted(used):                                  # remember the pick, close the pause menu,
        a = Asm()                                             # and switch a moment later (once unpaused)
        a.hash(20, crc(src)); a.gset(20, G_PLAYAS)
        a.callg(F_RESUME)
        a.callg(H['createtimer'], [('g', L_APPLY), 0.1, 1])
        a.ret()
        new[crc('dbg_pa_' + src)] = a.w
    for _, ofn in gallery_ops:                                # gallery controls (functions in l_test.ds)
        a = Asm(); a.callg(F_RESUME); a.callg(H['createtimer'], [('g', crc(ofn)), 0.1, 1]); a.ret()
        new[crc('dbg_' + ofn)] = a.w
    a = Asm()
    a.gget(20, H['playermgr']); a.callm(20, H['player'], [0], ret=21)
    a.callm(21, H['person'], [], ret=22)
    a.callm(22, H['switchcharacter'], [('g', G_PLAYAS), ('g', F_SWITCHDONE)])
    a.ret()
    new[L_APPLY] = a.w

    # pause menu builder: add our line after its five, and move its two button hints down a little
    pb = funcs[F_PAUSE_BUILD]
    code = list(pb.code)
    ins = decode(code)
    at = next(i.pc for i in ins if i.op == 5 and i.ext[0] == CURSOR_TEX)
    hint_y = [i.pc for i in ins if i.op == 3 and abs(struct.unpack('>f', struct.pack('>I', i.ext[0]))[0] - 0.2) < 1e-6
              and i.pc > at]
    if len(hint_y) != 2:
        raise SystemExit('pause menu builder is not the expected retail code')
    for pc in hint_y:
        code[pc + 1] = f2w(0.14)
    extra = [7 | 9 << 8, L_PAUSEADD, 32 | 9 << 8 | 12 << 16 | 0 << 24, 1]   # g_dbg_pause_add() into r1
    out = code[:at] + extra + code[at:]
    for i in decode(out):                                     # jumps use absolute word indexes
        if i.op == 29 and i.X8 >= at:
            out[i.pc] = 29 | ((i.X8 + len(extra)) & 0xFFFFFF) << 8
        elif i.op in (30, 31) and i.X16 >= at:
            out[i.pc] = (i.word & 0xFFFF) | ((i.X16 + len(extra)) & 0xFFFF) << 16
    new[F_PAUSE_BUILD] = out

    out_funcs = []
    for f in g.funcs:
        out_funcs.append((f.name_hash, f.nparams, new.pop(f.name_hash) if f.name_hash in new else f.code))
    for h, code in new.items():
        out_funcs.append((h, 0, code))
    blob = bytearray(struct.pack('>II', MAGIC, len(out_funcs)))
    for h, np_, code in out_funcs:
        blob += struct.pack('>III', h, np_, len(code)) + struct.pack(f'>{len(code)}I', *code)
    tail = glob_raw[len(glob_raw) - Script(glob_raw).trailing:] if Script(glob_raw).trailing else b''
    blob += tail
    Script(bytes(blob))                                       # parses and decodes every function
    return bytes(blob)


def dol_patches():
    """[(address, new word, original word or None)] for main.dol."""
    hi, lo = IDENTITY >> 16, IDENTITY & 0xFFFF
    stubs = {3: [0x3C600000 | hi, 0x60630000 | lo, 0x4E800020],     # lis r3,hi; ori r3,r3,lo; blr
             0: [0x3C000000 | hi, 0x60000000 | lo, 0x4E800020]}     # lis r0,hi; ori r0,r0,lo; blr
    out, at, cave_of = [], CAVE, {}
    for reg in (3, 0):
        cave_of[reg] = at
        for w in stubs[reg]:
            out.append((at, w, None)); at += 4
    for addr, reg in MARKER_SITES:
        out.append((addr, 0x48000001 | ((cave_of[reg] - addr) & 0x03FFFFFC), LI_ZERO[reg]))   # bl stub
    for addr in AIM_RESET_SITES:
        out.append((addr, 0x38800000, 0x38800021))
    stub = at
    for w in (0x90830068, 0x38000000, 0x9003006C, 0x4E800020):   # stw r4,0x68(r3); li r0,0; stw r0,0x6C(r3); blr
        out.append((at, w, None)); at += 4
    out.append((SETBONEINDEX_STORE, 0x48000001 | ((stub - SETBONEINDEX_STORE) & 0x03FFFFFC), 0x90830068))
    assert at - CAVE <= 616
    return out


def build_dol(root):
    dol = bytearray(open(os.path.join(root, 'sys', 'main.dol'), 'rb').read())
    offs = struct.unpack_from('>18I', dol, 0); addrs = struct.unpack_from('>18I', dol, 0x48)
    sizes = struct.unpack_from('>18I', dol, 0x90)
    def off(va):
        for o, a, n in zip(offs, addrs, sizes):
            if a <= va < a + n: return o + va - a
        raise SystemExit(f'main.dol has no section at {va:08x}')
    if struct.unpack_from('>I', dol, off(CAVE))[0] != CAVE_HEAD:
        raise SystemExit('main.dol is not the retail RKLE executable (or is already patched)')
    patches = dol_patches()
    for va, new, orig in patches:
        o = off(va)
        if orig is not None and struct.unpack_from('>I', dol, o)[0] != orig:
            raise SystemExit(f'main.dol: unexpected code at {va:08x}; not the retail RKLE executable?')
        struct.pack_into('>I', dol, o, new)
    return bytes(dol), patches


def level_characters(game_files):
    """{level code: set of character descriptor names whose mesh, skin and skeleton the level holds}."""
    import convert_assets as ca
    from coraline.gamedata import GlobalData, LevelData, T_MESH, T_SKIN, T_BONES
    glob_data = GlobalData(game_files)
    chars = {c['name']: c for c in ca.character_descriptors(game_files)}
    want = {src for _, lst in PLAY_AS for _, src in lst}
    out = {}
    for code, _ in WORLDS:
        L = LevelData(game_files, 'l_' + code, glob_data)
        out[code] = {n for n in want if n in chars and L.get(T_MESH, chars[n]['mesh'])
                     and L.get(T_SKIN, chars[n]['mesh']) and L.get(T_BONES, chars[n]['skeleton'])}
    return out


def game_paths(game):
    game = os.path.abspath(game)
    if os.path.isdir(os.path.join(game, 'files', 'global')):
        return game, os.path.join(game, 'files')
    if os.path.isdir(os.path.join(game, 'global')):
        root = os.path.dirname(game)
        return (root if os.path.isdir(os.path.join(root, 'sys')) else None), game
    raise SystemExit(f'{game} does not look like an extracted Coraline disc (no files/global or global folder)')


def link_tree(src, dst):
    """Copy a directory tree using hard links where possible (falls back to copying)."""
    for dp, dns, fns in os.walk(src):
        rel = os.path.relpath(dp, src)
        os.makedirs(os.path.join(dst, rel), exist_ok=True)
        for f in fns:
            s, t = os.path.join(dp, f), os.path.join(dst, rel, f)
            if os.path.exists(t): continue
            try:
                os.link(s, t)
            except OSError:
                shutil.copy2(s, t)


def find_wit():
    for p in (shutil.which('wit'), r'C:\Program Files\Wiimm\WIT\wit.exe', r'C:\Program Files (x86)\Wiimm\WIT\wit.exe'):
        if p and os.path.isfile(p): return p
    return None


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('game'); ap.add_argument('--out'); ap.add_argument('--folder'); ap.add_argument('--wbfs')
    ap.add_argument('--riivolution')
    a = ap.parse_args()
    root, files = game_paths(a.game)
    patched = {'globals.ds': build_globals(files)}
    if not root:
        raise SystemExit('give the whole extracted disc (the folder with sys/ and files/): main.dol is patched too')
    dol, dol_patch = build_dol(root)
    print(f'patched main.dol: {len(dol_patch)} words')
    stale = ['char.ddf']        # patched by an earlier version of this tool; put back the original
    import make_test_level as mt                               # the gallery level (l_test)
    gd, gallery = mt.gallery_characters(files)
    clips = mt.gallery_clips(files, gd, gallery)
    assets = mt.collect_assets(files, gd, gallery)
    patched['wissions.ddf'] = mt.patch_wissions(files)
    test_script = mt.build_script(gallery, clips)
    print(f'gallery: {len(gallery)} characters on {len(mt.pages_of(gallery))} pages, '
          f'{sum(len(v) for v in clips.values())} clips, l_test.ds {len(test_script)} bytes')

    def write_test_level(dest_files):
        for line in mt.build_level_folder(files, dest_files, assets):
            print('  ' + line)
        p = os.path.join(dest_files, 'l_test', 'scripts', 'l_test.ds')
        os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, 'wb').write(test_script)
    for n, b in patched.items():
        print(f'patched {n}: {len(b)} bytes')
    rel = lambda n: os.path.join('global', 'scripts', n)
    if a.out:
        for n, b in patched.items():
            p = os.path.join(a.out, 'files', rel(n)); os.makedirs(os.path.dirname(p), exist_ok=True)
            open(p, 'wb').write(b); print('wrote', p)
        p = os.path.join(a.out, 'sys', 'main.dol'); os.makedirs(os.path.dirname(p), exist_ok=True)
        open(p, 'wb').write(dol); print('wrote', p)
        write_test_level(os.path.join(a.out, 'files'))
    if a.riivolution:
        gid = open(os.path.join(root, 'sys', 'boot.bin'), 'rb').read(6).decode('ascii', 'replace') if root else 'S'
        os.makedirs(os.path.join(a.riivolution, 'riivolution'), exist_ok=True)
        os.makedirs(os.path.join(a.riivolution, 'coraline_debug'), exist_ok=True)
        for n, b in patched.items():
            open(os.path.join(a.riivolution, 'coraline_debug', n), 'wb').write(b)
        for n in stale:
            q = os.path.join(a.riivolution, 'coraline_debug', n)
            if os.path.exists(q): os.remove(q)
        files_xml = '\n'.join(f'    <file disc="/global/scripts/{n}" external="{n}"/>' for n in patched)
        files_xml += '\n' + '\n'.join(
            f'    <memory offset="0x{va:08X}" value="{new:08X}"' + (f' original="{orig:08X}"' if orig is not None else '') + '/>'
            for va, new, orig in dol_patch)
        write_test_level(os.path.join(a.riivolution, 'coraline_debug'))
        files_xml += '\n    <folder disc="/l_test" external="l_test" create="true"/>'
        xml = f'''<wiidisc version="1">
  <id game="{gid[:4]}"/>
  <options>
    <section name="Coraline">
      <option name="Debug menu, Play As and gallery level">
        <choice name="Enabled"><patch id="coraline_debug"/></choice>
      </option>
    </section>
  </options>
  <patch id="coraline_debug" root="/coraline_debug">
{files_xml}
  </patch>
</wiidisc>
'''
        open(os.path.join(a.riivolution, 'riivolution', 'coraline_debug.xml'), 'w', encoding='utf-8').write(xml)
        print('wrote Riivolution patch under', a.riivolution)
    if a.folder or a.wbfs:
        if not root:
            raise SystemExit('--folder/--wbfs need the whole extracted disc (the folder with sys/ and files/)')
        dest = a.folder or os.path.splitext(a.wbfs)[0] + '_folder'
        if os.path.abspath(dest) == os.path.abspath(root):
            raise SystemExit('--folder must be a new folder, not the original extraction')
        link_tree(root, dest)
        for n in stale:
            target, orig = os.path.join(dest, 'files', rel(n)), os.path.join(files, rel(n))
            if os.path.exists(target) and open(target, 'rb').read() != open(orig, 'rb').read():
                os.remove(target)
                try: os.link(orig, target)
                except OSError: shutil.copy2(orig, target)
        for n, b in patched.items():
            target = os.path.join(dest, 'files', rel(n))
            if os.path.exists(target): os.remove(target)     # break the hard link before writing
            open(target, 'wb').write(b)
        target = os.path.join(dest, 'sys', 'main.dol')
        if os.path.exists(target): os.remove(target)                # break the hard link before writing
        open(target, 'wb').write(dol)
        write_test_level(os.path.join(dest, 'files'))
        print('patched disc folder:', dest, '(Dolphin: open', os.path.join(dest, 'sys', 'main.dol') + ')')
        if a.wbfs:
            wit = find_wit()
            if not wit:
                raise SystemExit('wit (Wiimms ISO Tools) was not found; install it or build the image yourself: '
                                 f'wit copy "{dest}" "{a.wbfs}" --wbfs')
            subprocess.check_call([wit, 'copy', dest, a.wbfs, '--wbfs', '--overwrite'])
            print('built', a.wbfs)


if __name__ == '__main__':
    main()
