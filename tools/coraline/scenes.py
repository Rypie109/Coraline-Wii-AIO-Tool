"""In-engine cutscenes: actors, animation sequences, voice-over timing and cameras.

How the engine stages a scene [CutsceneComponent, CutSceneInGameMgr, ActorComponent, CameraComponent]:

* A cutscene is a placed object (RomInstance) whose per-instance component list (entry kind 14)
  holds a 'cutscene' component and one ActorComponent (type 0x447556F9) per performer.
* ActorComponent fields: actor (the player, or an NPC's AI id), startmarker (key of a helper
  instance: the actor is beamed there, facing its heading), a table of animations (SkelAnim keys,
  played back to back) and a table of Voiceovers (VO event hashes). While an animation plays, every
  note-track key with flag 0x2000 plays the actor's next voice-over [ActorComponent::Update].
* VO events become sample names through the level's vo_<level>.ds functions (vol_coraline, ...).
* Cameras are camera components on the cutscene object and its children (instance entry kind 5:
  a Cam struct) animated by tracks: the instance's position / rotation tracks (eye, quaternion) and
  float tracks whose keys are stored in the Cam (near +88, far +92, fov +96, on/off +100). The first
  camera that is on is the one shown [CutSceneInGameMgr::GetCamera].

Per-instance component data (entry kind 14) is a record stream: u32 name, u8 type, u8 flags
(0x80 = last record), u16 record bytes, value. A type-0 record starts a component: its name is the
component's label and its value the component type. Type 6 values are tables: u32 count, items.
"""
import struct, math, re
import numpy as np
from .assets import RomInstance, AnimTrack, gltf_quat, TICKS_PER_SEC
from .hashes import crc

ACTOR, CUTSCENE, CAMERA = 0x447556F9, 0x0AFED0AD, 0x3B1CEE05
F_ACTOR, F_START, F_END = 0x992FC97A, crc('startmarker'), 0x79688B67
F_ANIMS, F_VO, F_HIDDEN = 0x94E60370, crc('Voiceovers'), 0x730A7100
PLAYER_IDS = {crc('player'), 0x8581A587 & 0xFFFFFFFF, (-2055287673) & 0xFFFFFFFF, (-1743160731) & 0xFFFFFFFF}
NOTE_VO, NOTE_RENDER = 0x2000, 0x8000


def k14_components(payload):
    comps, o = [], 0
    cur = None
    while payload is not None and o + 8 <= len(payload):
        name, typ, flg, size = struct.unpack_from('>IBBH', payload, o)
        if size < 8 or o + size > len(payload):
            break
        val = payload[o + 8:o + size]
        if typ == 0:
            cur = {'label': name, 'type': struct.unpack_from('>I', val)[0] if len(val) >= 4 else 0, 'fields': {}}
            comps.append(cur)
        elif cur is not None:
            cur['fields'][name] = (typ, val)
        o += size
        if flg & 0x80:
            break
    return comps


def field_u32(comp, name, default=0):
    v = comp['fields'].get(name)
    return struct.unpack_from('>I', v[1])[0] if v and len(v[1]) >= 4 else default


def field_table(comp, name):
    v = comp['fields'].get(name)
    if not v or len(v[1]) < 4:
        return []
    n = struct.unpack_from('>I', v[1])[0]
    return list(struct.unpack_from(f'>{n}I', v[1], 4)) if len(v[1]) >= 4 + 4 * n else []


# ============================================================================ scripted level events
#
# What moves the level during a cutscene [CutsceneComponent, CameraComponent::NotetrackCB,
# AnimatorComponent::Message, Deimos scripts]:
#   * at start the cutscene sends its 'play' message to every camera container;
#   * camera note-track keys send their message (word 8) to the camera's container and, with flag
#     0x200, call a script function (word 7);
#   * a message→script component (type 0x99194C8E) calls 'function' when it receives 'message';
#   * scripts send messages to objects (world.obj(key).message(msg)), start timers
#     (createtimer(fn, seconds)) and call each other;
#   * an AnimatorComponent (0x60BF9208) that receives its start message plays the object's own
#     tracks: optionally jumps to a start fraction, then plays (loop), plays to, or jumps to 'time'
#     (fractions of the track length);
#   * a Sound component (0xF88EC384) plays its FMOD event.

ANIMATOR, MSG_SCRIPT, SOUND = 0x60BF9208, 0x99194C8E, 0xF88EC384
# animator: the message it sends its own object when a play ends (AnimatorComponent::Update); 'destroy'
# removes a one-shot prop
F_ANIM_ENDMSG = 0x8C1D1043
DESTROY = crc('destroy')
# AiCreateComponent (an NPC spawn point): the AI's name and the script it runs when the NPC is created
AI_CREATE, F_AI_NAME, F_AI_CREATECB = 0x59593722, 0x992FC97A, 0x7A34B65C
# person:attachobject(marker, object) pins a copy of a level object to a skeleton marker
# (PersonSim::DAttachObject -> SkelMarker_GetSkelMarker): marker name hash -> marker type, from the
# executable's 22-entry table
MARKER_TYPES = {0x13cd95fd: 33, 0xe9c2a89e: 34, 0x8372886c: 35, 0xd3ae71bc: 36, 0x29a14cdf: 37, 0x43116c2d: 38,
                0x895e4245: 39, 0x73517f26: 40, 0x19e15fd4: 41, 0xdb5c44c2: 65, 0x215379a1: 66, 0xfafc5fc6: 97,
                0x00f362a5: 98, 0x8ebd12cb: 129, 0x1e020f5a: 130, 0xe40d3239: 131, 0x92c6c5df: 132,
                0x68c9f8bc: 133, 0x19a9767e: 134, 0xb6611db0: 135, 0x4c6e20d3: 136, 0x363bd6d8: 137}
F_STARTMSG, F_MESSAGE, F_FUNCTION = 0x8541406C, crc('message'), crc('function')
F_TIME, F_SETFIRST, F_FIRSTTIME, F_FLAGS = crc('time'), 0xD14D703E, 0x84A5DA07, 16
F_ISLOOP, F_PLAYTO_BIT, F_BIT2 = crc('isloop'), 0x6E023A40, 0xC4081B46
F_SOUNDNAME = crc('name')
_H = r'(H#[0-9a-f]{8}|H"[^"]*"|g_[0-9a-f]{8}|fn_[0-9a-f]{8})'


def _hv(tok):
    tok = tok.strip()
    if tok.startswith('H#'): return int(tok[2:], 16)
    if tok.startswith('H"'): return crc(tok[2:-1])
    if tok.startswith(('g_', 'fn_')): return int(tok.split('_', 1)[1], 16)
    return crc(tok)


def script_actions(script_blobs):
    """function hash -> [('send', obj, msg) | ('timer', fn, seconds) | ('call', fn)] for compiled scripts
    (later scripts override earlier ones, like the VM's global table)."""
    from .dscript import Script, Namer
    from .dsdecomp import decompile_script
    W, OBJ, MSG, TIMER, TRANS, OBJMSG, ATTACH = (f'{crc(n):08x}' for n in ('world', 'obj', 'message', 'createtimer',
                                                                            'dotransition', 'objmessage', 'attachobject'))
    re_attach = re.compile(rf'\.f_{ATTACH}\(r\d+, {_H}, {_H}\)')
    # world.obj(key).message(msg) and world.objmessage(key, msg) (DWorld::ObjMessage) send the same message
    re_send = re.compile(rf'g_{W}\.f_{OBJ}\(g_{W}, {_H}\)\.f_{MSG}\(r\d+, {_H}|g_{W}\.f_{OBJMSG}\(g_{W}, {_H}, {_H}')
    re_timer = re.compile(rf'g_{TIMER}\({_H}, ([\d.]+)')
    re_trans = re.compile(rf'g_{W}\.f_{TRANS}\(g_{W}, {_H}, {_H}\)')
    re_call = re.compile(r'^\s*(?:r\d+ = )?((?:g|fn)_[0-9a-f]{8})\((.*)\)\s*$')
    funcs = {}
    for blob in script_blobs:
        try:
            text, _ = decompile_script(Script(blob), Namer(None))
        except Exception:
            continue
        cur = None
        for line in text.splitlines():
            m = re.match(r'^function fn_([0-9a-f]{8})\(', line)
            if m:
                cur = funcs[int(m.group(1), 16)] = []
                continue
            if cur is None or line.startswith('end'):
                continue
            for m in re_send.finditer(line):
                obj, msg = (m.group(1), m.group(2)) if m.group(1) else (m.group(3), m.group(4))
                if ('send', _hv(obj), _hv(msg)) not in cur:
                    cur.append(('send', _hv(obj), _hv(msg)))
            for m in re_attach.finditer(line):
                cur.append(('attach', _hv(m.group(1)), _hv(m.group(2))))
            m = re_timer.search(line)
            if m: cur.append(('timer', _hv(m.group(1)), float(m.group(2))))
            m = re_trans.search(line)
            if m: cur.append(('call', _hv(m.group(2))))
            m = re_call.match(line)
            if m and not re_send.search(line): cur.append(('call', _hv(m.group(1))))
    return funcs


def fev_event_sounds(names):
    """FMOD event name hash -> wav base names, from the .fev name dump (event, then its wav paths)."""
    out, cur = {}, None
    for n in names:
        if n.lower().startswith('wavs/') or n.lower().endswith('.wav'):
            if cur is not None:
                out.setdefault(cur, []).append(n.replace('\\', '/').rsplit('/', 1)[-1].rsplit('.', 1)[0])
        else:
            cur = crc(n)
    return out


def vo_event_map(script_bytes):
    """VO event hash -> [sample name hashes] from a compiled vo_<level>.ds."""
    from .dscript import Script
    out = {}
    try:
        sc = Script(script_bytes)
    except Exception:
        return out
    for fn in sc.funcs:
        ins = fn.ins
        event = None
        for i, x in enumerate(ins):
            if x.op == 5 and x.ext:                                   # LOADHASH
                h = x.ext[0]
                nxt = ins[i + 1] if i + 1 < len(ins) else None
                if nxt is not None and nxt.op == 16:                  # followed by EQ: an event test
                    event = h
                elif nxt is not None and nxt.op == 34 and event is not None:   # returned: a sample
                    out.setdefault(event, []).append(h)
    return out


class SceneExtractor:
    def __init__(self, level, insts, anim_by_key, tracks_by_key, vo_map, vo_samples, char_for_anim,
                 archetypes=None, scripts=None, sound_events=None):
        self.archetypes = archetypes or {}  # archetype hash -> [(type, body, schema fields)]
        self.scripts = scripts or {}        # function hash -> actions
        self.sound_events = sound_events or {}
        self.level = level
        self.insts = insts                  # key -> RomInstance
        self.anim_by_key = anim_by_key      # SkelAnim key -> SkelAnim
        self.tracks_by_key = tracks_by_key  # key -> [AnimTrack] (level / gameplay datasets)
        self.vo_map = vo_map                # event -> [sample hashes]
        self.vo_samples = vo_samples        # sample hash -> sample name
        self.char_for_anim = char_for_anim  # (SkelAnim, actor label, is_player) -> character id or None

    # ------------------------------------------------------------------ helpers
    def world(self, ri):
        """World position / glTF rotation of a top-level or child instance (parents resolved)."""
        parent = self.parent_of.get(ri.key)
        pos = np.array(ri.position, np.float64)
        q = np.array(gltf_quat(ri.rotation) if ri.has_rotation else (0, 0, 0, 1), np.float64)
        if parent is None:
            return pos, q
        ppos, pq = self.world(parent)
        return ppos + _qrot(pq, pos), _qmul(pq, q)

    def cameras_of(self, ri, depth=0):
        out = []
        if ri.entry(5) is not None:
            out.append(ri)
        if depth < 6:
            for c in ri.children:
                ch = self.insts.get(c)
                if ch is not None:
                    out += self.cameras_of(ch, depth + 1)
        return out

    # ------------------------------------------------------------------ scripted events
    def components(self, ri):
        """[(type, {field hash: raw 4 bytes})]: archetype defaults overlaid with per-instance values."""
        defaults = {}
        for ctype, body, fields in self.archetypes.get(ri.archetype, []):
            d = {}
            for fl in fields:
                o = fl['offset']
                if o + 4 <= len(body):
                    d[int(fl['name_hash'], 16)] = body[o:o + 4]
            d[F_FLAGS] = body[16:20] if len(body) >= 20 else b'\0\0\0\0'
            defaults.setdefault(ctype, []).append(d)
        out, used = [], set()
        for c in k14_components(ri.entry(14)):
            base = dict(defaults.get(c['type'], [{}])[0])
            for fh, (typ, val) in c['fields'].items():
                base[fh] = val[:4] if len(val) >= 4 else val
            if c['type'] == ANIMATOR or any(fh in c['fields'] for fh in (F_ISLOOP, F_PLAYTO_BIT, F_BIT2)):
                bits = 0
                for i, fh in enumerate((F_ISLOOP, F_PLAYTO_BIT, F_BIT2)):
                    v = c['fields'].get(fh)
                    if v is not None and len(v[1]) >= 4 and struct.unpack_from('>I', v[1])[0]:
                        bits |= 1 << i
                    elif v is None and F_FLAGS in base:
                        bits |= struct.unpack_from('>I', base[F_FLAGS])[0] & (1 << i)
                base[F_FLAGS] = struct.pack('>I', bits)
            out.append((c['type'], base)); used.add(c['type'])
        for ctype, lst in defaults.items():
            if ctype not in used:
                out += [(ctype, d) for d in lst]
        return out

    def ambient(self):
        """Objects whose AnimatorComponent is on at load [Component on flag -> AnimatorComponent::TurnOn]:
        they animate by themselves in game (loops, one-shot settles). Everything else waits for a message."""
        F_ON = 0x8DDAF3EE
        out = []
        for ri in self.insts.values():
            for ctype, d in self.components(ri):
                if ctype != ANIMATOR or not (F_ON in d and struct.unpack_from('>I', d[F_ON])[0]):
                    continue
                flags = struct.unpack_from('>I', d.get(F_FLAGS, b'\0\0\0\0'))[0]
                t0, t1 = self.track_range(ri)
                if t1 <= t0:
                    continue
                ev = {'object': f'{ri.key:08x}', 'time': 0.0,
                      'mode': 'loop' if flags & 1 else 'playto' if flags & 2 else 'set',
                      'to': round(struct.unpack_from('>f', d[F_TIME])[0], 4) if F_TIME in d else 1.0,
                      'trackSeconds': round((t1 - t0) / TICKS_PER_SEC, 4), 'trackStart': round(t0 / TICKS_PER_SEC, 4)}
                if F_SETFIRST in d and struct.unpack_from('>I', d[F_SETFIRST])[0] and F_FIRSTTIME in d:
                    ev['from'] = round(struct.unpack_from('>f', d[F_FIRSTTIME])[0], 4)
                out.append(ev)
                break
        return out

    def track_range(self, ri):
        """(first, last) key time in ticks over an object's animation tracks [TimeCtrl_Init]."""
        ts = [ri.track(k) for k in (21, 22, 23, 24, 25)] + self.tracks_by_key.get(ri.key, [])
        ts = [x for x in ts if x is not None and x.count]
        if not ts:
            return 0.0, 0.0
        return min(x.times[0] for x in ts), max(x.times[-1] for x in ts)

    def note_tracks(self, ri):
        t = ri.track(23)
        if t is not None and t.type == 10:
            return t
        for x in self.tracks_by_key.get(ri.key, []):
            if x.type == 10:
                return x
        return None

    def level_events(self, ri, comps, actors, cams_ri):
        """Simulate the scene's message chain; returns (object animations, sounds, unresolved)."""
        import heapq
        u = lambda d, f, dflt=0: struct.unpack_from('>I', d[f])[0] if f in d and len(d[f]) >= 4 else dflt
        fl = lambda d, f, dflt=0.0: struct.unpack_from('>f', d[f])[0] if f in d and len(d[f]) >= 4 else dflt
        starts = [np.array(a['start']) for a, _ in actors]
        queue, seq = [], [0]

        def push(t, kind, *args):
            seq[0] += 1
            if seq[0] < 400:
                heapq.heappush(queue, (round(t, 4), seq[0], kind, args))

        cut_comp = next((c for c in self.components(ri) if c[0] == CUTSCENE), None)
        play_msg = u(cut_comp[1], 0xF95780B4, crc('play')) if cut_comp else crc('play')
        for cam in cams_ri:
            push(0.0, 'send', cam.key, play_msg, 0)
            nt = self.note_tracks(cam)
            if nt is None:
                continue
            firsts = [x.times[0] for x in [cam.track(21), cam.track(22), nt] if x is not None and x.count]
            t0 = min(firsts) if firsts else 0.0
            for tt, flags, w in nt.notes():
                ts = max(0.0, (tt - t0) / TICKS_PER_SEC)
                if flags & 0x200 and len(w) > 7 and w[7]: push(ts, 'call', w[7], 0)
                if len(w) > 8 and w[8]: push(ts, 'send', cam.key, w[8], 0)
        for a, comp in actors:
            for item, anim in comp:
                if anim is None or anim.notetrack is None: continue
                s = anim.interval()[0]
                for tt, flags, w in anim.notetrack.notes():
                    if flags & 0x200 and len(w) > 7 and w[7]:
                        push(item['start'] + max(0.0, (tt - s) / TICKS_PER_SEC), 'call', w[7], 0)
        objs, sounds, unresolved, seen, hides = [], [], set(), set(), []
        while queue:
            t, _, kind, args = heapq.heappop(queue)
            if kind == 'call':
                fn, depth = args
                if depth > 8 or fn not in self.scripts:
                    if fn not in self.scripts: unresolved.add(f'fn {fn:08x}')
                    continue
                for act in self.scripts[fn]:
                    if act[0] == 'send': push(t, 'send', act[1], act[2], depth + 1)
                    elif act[0] == 'timer': push(t + act[2], 'call', act[1], depth + 1)
                    elif act[0] == 'call': push(t, 'call', act[1], depth + 1)
                continue
            key, msg, depth = args
            if (key, msg, t) in seen: continue
            seen.add((key, msg, t))
            target = self.insts.get(key)
            redirected = None
            if target is not None and starts:
                near = min(np.linalg.norm(np.array(self.world(target)[0]) - s) for s in starts)
                if near > 20 and target.archetype:
                    # shared scripts name the Normal World copy of an object; use the twin next to the actor
                    cands = [(min(np.linalg.norm(np.array(self.world(o)[0]) - s) for s in starts), o)
                             for o in self.insts.values() if o.archetype == target.archetype and o.key != key]
                    cands = [c for c in cands if c[0] < 6]
                    if cands:
                        redirected, target = key, min(cands, key=lambda c: c[0])[1]
            if target is None:
                unresolved.add(f'obj {key:08x}'); continue
            if msg == DESTROY and key in self.insts:      # the named object itself, never a twin
                hides.append({'time': t, 'object': f'{key:08x}'})
            for ctype, d in self.components(target):
                if ctype == MSG_SCRIPT and u(d, F_MESSAGE) == msg and u(d, F_FUNCTION):
                    push(t, 'call', u(d, F_FUNCTION), depth + 1)
                elif ctype == ANIMATOR and u(d, F_STARTMSG) == msg:
                    flags = u(d, F_FLAGS)
                    t0, t1 = self.track_range(target)
                    D = max(t1 - t0, 1.0)
                    ev = {'time': t, 'object': f'{target.key:08x}', 'to': round(fl(d, F_TIME, 1.0), 4),
                          'mode': 'loop' if flags & 1 else 'playto' if flags & 2 else 'set',
                          'trackSeconds': round(D / TICKS_PER_SEC, 4), 'trackStart': round(t0 / TICKS_PER_SEC, 4)}
                    if u(d, F_SETFIRST): ev['from'] = round(fl(d, F_FIRSTTIME), 4)
                    if redirected: ev['redirectedFrom'] = f'{redirected:08x}'
                    objs.append(ev)
                    if ev['mode'] == 'playto' and u(d, F_ANIM_ENDMSG):
                        span = abs(ev['to'] - ev.get('from', 0.0)) * ev['trackSeconds']
                        push(t + span, 'send', target.key, u(d, F_ANIM_ENDMSG), depth + 1)
                    # notes inside the played segment [AnimCtrl2::NoteTrackCB]: word 5 sound,
                    # word 7 script function (flag 0x200), word 8 message to the object itself
                    nt = self.note_tracks(target)
                    if nt is not None and ev['mode'] != 'set':
                        a = ev.get('from', 0.0) * D + t0
                        b = (ev['to'] if ev['mode'] == 'playto' else 1.0) * D + t0
                        lo, hi = min(a, b), max(a, b)
                        for tt, nflags, w in nt.notes():
                            if not (lo <= tt <= hi): continue
                            te = t + abs(tt - a) / TICKS_PER_SEC
                            if len(w) > 5 and w[5]:
                                sounds.append({'time': round(te, 4), 'object': f'{target.key:08x}', 'event': f'{w[5]:08x}',
                                               'samples': self.sound_events.get(w[5], [])})
                            if nflags & 0x200 and len(w) > 7 and w[7]: push(te, 'call', w[7], depth + 1)
                            if len(w) > 8 and w[8]: push(te, 'send', target.key, w[8], depth + 1)
                elif ctype == SOUND and u(d, F_STARTMSG) == msg and u(d, F_SOUNDNAME):
                    ev = u(d, F_SOUNDNAME)
                    sounds.append({'time': t, 'object': f'{target.key:08x}', 'event': f'{ev:08x}',
                                   'samples': self.sound_events.get(ev, [])})
        return objs, sounds, sorted(unresolved), hides

    def float_track(self, key):
        if not key:
            return None
        for t in self.tracks_by_key.get(key, []):
            if t.values is not None and t.values.shape[1] == 1:
                return t
        return None

    # ------------------------------------------------------------------ extraction
    def run(self):
        self.parent_of = {}
        for ri in self.insts.values():
            for c in ri.children:
                self.parent_of.setdefault(c, ri)
        scenes = []
        for ri in self.insts.values():
            comps = k14_components(ri.entry(14))
            if not any(c['type'] == CUTSCENE for c in comps):
                continue
            s = self.scene(ri, comps)
            if s['actors'] or s['cameras']:
                scenes.append(s)
        scenes.sort(key=lambda s: s['name'])
        return scenes

    def scene(self, ri, comps):
        from .export import Names
        actors = [self.actor(c) for c in comps if c['type'] == ACTOR]
        actors = [a for a in actors if a]
        cams_ri = self.cameras_of(ri)
        cams = [self.camera(c) for c in cams_ri]
        cams = [c for c in cams if c]
        objs, sounds, unresolved, hides = self.level_events(ri, comps, [(a, a.pop('_anims')) for a in actors], cams_ri)
        dur = max([a['duration'] for a in actors] + [c['duration'] for c in cams] + [0.5])
        names = sorted({c['name'].rsplit('_', 2)[0] for a in actors for c in a['clips'] if c['name']})
        return {'id': f'{ri.key:08x}', 'name': (names[0] if names else f'scene_{ri.key:08x}'),
                'position': [round(x, 4) for x in self.world(ri)[0]], 'duration': round(dur, 3),
                'actors': actors, 'cameras': cams, 'objects': objs, 'sounds': sounds, 'hides': hides,
                'unresolvedEvents': unresolved}

    def actor(self, comp):
        actor_id = field_u32(comp, F_ACTOR)
        is_player = actor_id in PLAYER_IDS
        start = self.insts.get(field_u32(comp, F_START))
        anims = [self.anim_by_key.get(k) for k in field_table(comp, F_ANIMS)]
        keys = field_table(comp, F_ANIMS)
        if not keys:
            return None
        pos, rot = self.world(start) if start is not None else (np.zeros(3), np.array([0, 0, 0, 1.0]))
        clips, t0 = [], 0.0
        notes, pairs = [], []
        for k, a in zip(keys, anims):
            if a is None:
                clips.append({'key': f'{k:08x}', 'name': None, 'start': round(t0, 4), 'duration': 0.0, 'missing': True})
                continue
            s, e = a.interval()
            d = max((e - s) / TICKS_PER_SEC, 1 / 30)
            clips.append({'key': f'{k:08x}', 'name': a.name, 'start': round(t0, 4), 'duration': round(d, 4)})
            pairs.append((clips[-1], a))
            if a.notetrack is not None:
                for tt, flags, _ in a.notetrack.notes():
                    if s - 1 <= tt <= e + 1:
                        notes.append((t0 + max(0.0, (tt - s) / TICKS_PER_SEC), flags))
            t0 += d
        notes.sort()
        vo_events = field_table(comp, F_VO)
        vo_times = [t for t, f in notes if f & NOTE_VO]
        voice = []
        for i, ev in enumerate(vo_events):
            samples = [self.vo_samples[h] for h in self.vo_map.get(ev, []) if h in self.vo_samples]
            if not samples and ev in self.vo_samples:
                samples = [self.vo_samples[ev]]
            voice.append({'event': f'{ev:08x}', 'time': round(vo_times[i], 4) if i < len(vo_times) else None,
                          'sample': samples[0] if samples else None, 'alternatives': samples[1:]})
        hidden = bool(field_u32(comp, F_HIDDEN))
        toggles = [round(t, 4) for t, f in notes if f & NOTE_RENDER]
        first = next((a for a in anims if a is not None), None)
        character = self.char_for_anim(first, comp['label'], is_player) if first is not None else None
        attach = [] if is_player else self.attachments(self.ai_createcb().get(actor_id))
        return {'label': comp['label'], 'actor': 'player' if is_player else f'{actor_id:08x}', 'character': character,
                'attachments': attach,
                'start': [round(x, 5) for x in pos], 'rotation': [round(x, 6) for x in rot], 'clips': clips,
                'voice': voice, 'hiddenAtStart': hidden, 'renderToggles': toggles, 'duration': round(t0, 4),
                '_anims': pairs}

    def ai_createcb(self):
        """AI name -> create-callback function hash, from every spawn point of the level."""
        if getattr(self, '_ai_cb', None) is None:
            self._ai_cb = {}
            for ri in self.insts.values():
                for ctype, d in self.components(ri):
                    if ctype == AI_CREATE and F_AI_NAME in d and F_AI_CREATECB in d:
                        name, cb = (struct.unpack_from('>I', d[f])[0] for f in (F_AI_NAME, F_AI_CREATECB))
                        if name and cb:
                            self._ai_cb.setdefault(name, cb)
        return self._ai_cb

    def attachments(self, fn, depth=0):
        """[{object, marker, markerType}] that a script function (and the functions it calls) attaches."""
        out = []
        if not fn or depth > 3:
            return out
        for act in self.scripts.get(fn, []):
            if act[0] == 'attach' and act[2] in self.insts:
                out.append({'object': f'{act[2]:08x}', 'marker': f'{act[1]:08x}', 'markerType': MARKER_TYPES.get(act[1])})
            elif act[0] == 'call':
                out += self.attachments(act[1], depth + 1)
        return out

    def camera(self, ri):
        c = ri.entry(5)
        w = struct.unpack_from(f'>{len(c) // 4}f', c)
        wi = struct.unpack_from(f'>{len(c) // 4}I', c)
        if len(w) < 26:
            return None
        ctype = wi[0]
        target, eye = list(w[1:4]), list(w[4:7])
        quat = list(w[7:11])
        near, far, fov, aspect, roll = w[15], w[16], w[17], w[18], w[11]
        pos_t, rot_t, roll_t = ri.track(21), ri.track(22), None
        if rot_t is not None and not rot_t.is_quat: rot_t = None
        for t in self.tracks_by_key.get(ri.key, []):      # dataset copies (by channel)
            if t.channel == 1 and pos_t is None and t.values is not None and t.values.shape[1] == 3: pos_t = t
            if t.channel == 2 and rot_t is None and t.is_quat: rot_t = t
            if t.channel == 4 and t.values is not None and t.values.shape[1] == 1: roll_t = t   # roll angle (+44)
        tracks = {}
        end = 0.0

        def sample(track, quat_=False):
            nonlocal end
            if track is None or track.count == 0 or track.values is None:
                return None
            ts = track.sample_times(track.times[0], track.times[-1])
            vals = []
            for t in ts:
                v = track.eval(t)
                if quat_:
                    v = gltf_quat(_qn(v))
                vals.append([round(float(x), 5) for x in v])
            if quat_:
                for i in range(1, len(vals)):
                    if np.dot(vals[i], vals[i - 1]) < 0: vals[i] = [-x for x in vals[i]]
            end = max(end, track.times[-1] / TICKS_PER_SEC)
            return {'t': [round(t / TICKS_PER_SEC, 4) for t in ts], 'v': vals}

        tracks['eye'] = sample(pos_t)
        has_quat = any(abs(x) > 1e-6 for x in quat) or (rot_t is not None)
        if rot_t is not None:
            tracks['rotation'] = sample(rot_t, True)
        if roll_t is not None:
            tracks['roll'] = sample(roll_t)
        names = {'near': 22, 'far': 23, 'fov': 24, 'on': 25, 'target': 19}
        for nm, idx in names.items():
            tk = self.float_track(wi[idx]) if nm != 'target' else None
            if nm == 'target' and wi[idx]:
                tk = next((t for t in self.tracks_by_key.get(wi[idx], []) if t.values is not None and t.values.shape[1] == 3), None)
            if tk is not None:
                tracks[nm] = sample(tk)
        parent = self.parent_of.get(ri.key)
        ppos, pq = self.world(parent) if parent is not None else (np.zeros(3), np.array([0, 0, 0, 1.0]))
        return {'key': f'{ri.key:08x}', 'type': ctype, 'mode': 'quaternion' if has_quat else 'lookat',
                'eye': [round(x, 5) for x in eye], 'target': [round(x, 5) for x in target],
                'rotation': [round(x, 6) for x in gltf_quat(_qn(quat))] if any(abs(x) > 1e-6 for x in quat) else None,
                'roll': w[11], 'near': near, 'far': far, 'fovH': fov, 'aspect': aspect,
                'parentPosition': [round(x, 5) for x in ppos], 'parentRotation': [round(x, 6) for x in pq],
                'tracks': {k: v for k, v in tracks.items() if v}, 'duration': round(end, 4)}


def _qn(q):
    n = math.sqrt(sum(x * x for x in q))
    return tuple(x / n for x in q) if n > 1e-12 else (0.0, 0.0, 0.0, 1.0)


def _qmul(a, b):
    ax, ay, az, aw = a; bx, by, bz, bw = b
    return np.array([aw * bx + ax * bw + ay * bz - az * by, aw * by - ax * bz + ay * bw + az * bx,
                     aw * bz + ax * by - ay * bx + az * bw, aw * bw - ax * bx - ay * by - az * bz])


def _qrot(q, v):
    x, y, z, w = q
    u = np.array([x, y, z]); s = w
    return 2 * np.dot(u, v) * u + (s * s - np.dot(u, u)) * np.asarray(v) + 2 * s * np.cross(u, v)
