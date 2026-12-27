"""crash_log.txt: what went wrong in the app or in the viewer page, kept between runs.

The viewer (viewer/crash.js) posts its errors, graphics resets and a heartbeat to /api/crash. A page that
stops without saying goodbye (a crashed or frozen tab) is reported from its last heartbeat. The app keeps a
small session file while it runs; finding one at start means the previous run did not close normally.
Nothing leaves the PC, and the user's home folder is written as ~ so the file can be shared."""
import os, re, sys, json, time, platform, threading, traceback

MAX_BYTES = 512 * 1024
BEAT_LOST = 40                  # seconds without a heartbeat (the page sends one every 10) before it counts as gone
FIELDS = (('where', 'Where'), ('doing', 'Doing'), ('open', 'Page open for'), ('inlevel', 'Here for'), ('memory', 'Memory'),
          ('gpu', 'Graphics'), ('scene', 'Loaded'), ('browser', 'Browser'))


def clean(v, n):
    """Text from the page: plain, one line, bounded."""
    return re.sub(r'[\x00-\x1f\x7f]+', ' ', str(v)).strip()[:n]


class CrashLog:
    def __init__(self, folder, app, lost_after=BEAT_LOST, tick=5):
        self.path = os.path.join(folder, 'crash_log.txt')
        self.session_path = os.path.join(folder, 'last_session.json')
        self.app, self.lost_after, self.tick = app, lost_after, tick
        self.lock = threading.RLock()
        self.pages = {}                 # page id -> {'info', 'seen', 'hidden', 'lost'}
        self.closed = {}                # page id -> sequence number of its goodbye
        self.session = None
        self.stop = threading.Event()

    # ---------------------------------------------------------------- writing
    def add(self, title, text='', info=None):
        lines = ['=' * 78, f'{time.strftime("%Y-%m-%d %H:%M:%S")}  {title}', f'  {"Tool":<14} {self.app}, {platform.platform()}']
        lines += [f'  {label:<14} {info[k]}' for k, label in FIELDS if info and info.get(k)]
        lines += ['  ' + x for x in str(text).rstrip().splitlines()]
        out = '\n'.join(lines) + '\n\n'
        home = os.path.expanduser('~')
        if len(home) > 3:
            for h in {home, home.replace('\\', '/'), home.replace('\\', '\\\\')}:
                out = re.sub(re.escape(h), '~', out, flags=re.I)
        with self.lock:
            try:
                os.makedirs(os.path.dirname(self.path), exist_ok=True)
                if os.path.isfile(self.path) and os.path.getsize(self.path) > MAX_BYTES:    # drop the oldest half
                    old = open(self.path, encoding='utf-8', errors='replace').read()[-MAX_BYTES // 2:]
                    cut = old.find('=' * 78)
                    with open(self.path, 'w', encoding='utf-8') as f:
                        f.write(old[cut:] if cut >= 0 else '')
                with open(self.path, 'a', encoding='utf-8') as f:
                    f.write(out)
            except OSError:
                pass

    def exception(self, title, exc_type, exc, tb):
        self.add(title, ''.join(traceback.format_exception(exc_type, exc, tb)))

    # ---------------------------------------------------------------- the app itself
    def start(self, session=False):
        """Hooks uncaught errors and watches the viewer pages. session: also notice an unclean end of the last run."""
        old_hook, old_thread = sys.excepthook, threading.excepthook

        def hook(t, e, tb):
            if not issubclass(t, KeyboardInterrupt): self.exception('The tool crashed', t, e, tb)
            old_hook(t, e, tb)

        def thread_hook(a):
            if a.exc_type is not SystemExit: self.exception('Error in the tool (background task)', a.exc_type, a.exc_value, a.exc_traceback)
            old_thread(a)
        sys.excepthook, threading.excepthook = hook, thread_hook
        if session:
            try:
                last = json.load(open(self.session_path, encoding='utf-8'))
            except Exception:
                last = None
            if isinstance(last, dict):
                info = last.get('page') if isinstance(last.get('page'), dict) else None
                self.add('The tool did not close normally last time',
                         f'It started {last.get("started")} and was last running {last.get("alive")}. Either it crashed, it was forced to '
                         'close, or the PC shut down or restarted.' + ('\nThe details above are from the viewer page that was open.' if info else ''), info)
            self.session = {'started': time.strftime('%Y-%m-%d %H:%M:%S')}
            self.save_session()
        threading.Thread(target=self.watch, daemon=True).start()

    def save_session(self):
        if self.session is None:
            return
        with self.lock:
            live = [p for p in self.pages.values() if not p['lost']]
            data = dict(self.session, alive=time.strftime('%Y-%m-%d %H:%M:%S'),
                        page=max(live, key=lambda p: p['seen'])['info'] if live else None)
            try:
                os.makedirs(os.path.dirname(self.session_path), exist_ok=True)
                with open(self.session_path + '.tmp', 'w', encoding='utf-8') as f:
                    json.dump(data, f)
                os.replace(self.session_path + '.tmp', self.session_path)
            except OSError:
                pass

    def close(self):
        """A normal exit."""
        self.stop.set()
        with self.lock:
            if self.session is not None:
                self.session = None
                try: os.remove(self.session_path)
                except OSError: pass

    # ---------------------------------------------------------------- the viewer page
    def watch(self):
        last, saved = time.time(), 0
        while not self.stop.wait(self.tick):
            now = time.time()
            with self.lock:
                if now - last > self.tick + 10:                 # the PC slept: nobody could send anything
                    for p in self.pages.values(): p['seen'] = now
                for k, p in list(self.pages.items()):
                    age = now - p['seen']
                    if age > 3600: del self.pages[k]
                    elif age > self.lost_after and not p['hidden'] and not p['lost']:
                        p['lost'] = True
                        self.add('The viewer page crashed or froze', f'It stopped answering {age:.0f} seconds ago without being closed. Either the '
                                 'browser tab crashed or froze, or the browser was forced to close.\nThe details above are from just before.', p['info'])
                if now - saved > 14:
                    saved = now; self.save_session()
            last = now

    def page_message(self, m):
        """One JSON message of viewer/crash.js: {id, seq, kind: beat | error | gpulost | gpuback | bye, hidden, info, text}."""
        if not isinstance(m, dict): return
        pid, kind, seq = clean(m.get('id', ''), 40), m.get('kind'), m.get('seq')
        if not pid or not isinstance(seq, int): return
        raw = m.get('info') if isinstance(m.get('info'), dict) else {}
        info = {k: clean(raw[k], 300) for k, _ in FIELDS if raw.get(k)}
        text = '\n'.join(clean(x, 400) for x in str(m.get('text') or '')[:6000].splitlines()[:40])
        with self.lock:
            if seq <= self.closed.get(pid, -1): return          # overtaken by the page's goodbye
            if kind == 'bye':
                self.pages.pop(pid, None); self.closed[pid] = seq
                while len(self.closed) > 200: self.closed.pop(next(iter(self.closed)))
                return
            now, p = time.time(), self.pages.get(pid)
            if p and p['lost']:
                self.add('The viewer page is answering again', f'It was frozen for about {now - p["seen"]:.0f} seconds.', info)
            if p is None and len(self.pages) >= 50: return
            self.pages[pid] = {'info': info, 'seen': now, 'hidden': bool(m.get('hidden')), 'lost': False}
        if kind == 'error': self.add('Error in the viewer', text, info)
        elif kind == 'gpulost':
            self.add('The graphics driver stopped (the 3D view lost its picture)', 'Usually the driver was reset or ran out of memory. ' + text, info)
        elif kind == 'gpuback': self.add('The 3D view got its picture back', text, info)
