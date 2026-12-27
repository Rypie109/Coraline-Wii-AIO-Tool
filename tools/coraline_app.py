"""Coraline Wii AIO Tool: a desktop app for an extracted copy of the game. It converts the game for the
3D viewer (levels, cutscenes, characters, sounds, movies) and hosts the level editor (level_editor.py).

usage: CoralineWiiAIO.exe [game folder] [options]       (or: python -I coraline_app.py ...)

  game folder    the extracted disc: Dolphin "Extract Entire Disc" output, its files/ folder, or any
                 folder that contains global/global.wii. Without it, the last folder used is opened,
                 or the window asks for one.
  --cache DIR    where converted files go (default: %LOCALAPPDATA%/CoralineViewer/<game id>)
  --no-video     skip converting the movies (about 1.9 GB)
  --rebuild      convert again from scratch
  --port N       first port to try (default 8765)
  --no-browser   do not open the browser automatically
  --headless     no window: print progress to the console (see CoralineWiiAIO.bat)
  --editor       open the level editor as well

The first run converts the game (about 2 minutes) while the viewer shows the progress; later runs
reuse the converted files and open immediately. Nothing is written to the game folder.
"""
import os, sys, re, json, time, shutil, hashlib, threading, subprocess, argparse, webbrowser, traceback
import multiprocessing

FROZEN = getattr(sys, 'frozen', False)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = getattr(sys, '_MEIPASS', None) or os.path.dirname(HERE)      # the bundle in the exe, else the repo
VIEWER_DIR = os.path.join(ROOT, 'viewer')
ICON = os.path.join(ROOT, 'viewer', 'icon.ico')
ICON_PNG = os.path.join(ROOT, 'viewer', 'icon-64.png')
if not FROZEN:
    sys.path.insert(0, HERE)

APP_NAME = 'Coraline Wii AIO Tool'
APP_VERSION = '1.1.3'
CONVERTER_VERSION = 7          # bump when the converters change output in an incompatible way
MARKERS = ('global/global.wii', 'global/scripts/char.ddf', 'global/a_strm_s.wii')
APPDIR = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.join(os.path.expanduser('~'), '.cache'), 'CoralineViewer')
LOG_PATH = os.path.join(APPDIR, 'log.txt')            # what the converter did; starts afresh on every run
# what each stage needs on disk, roughly (bytes)
STAGE_SIZE = {'assets': 0.75e9, 'skies': 1e6, 'media': 0.25e9, 'video': 1.9e9}
# top-level entries the converters create in a cache folder (a rebuild or delete removes only these)
OUTPUTS = ('animations', 'audio', 'characters', 'levels', 'scenes', 'system', 'textures', 'video',
           'catalog.json', 'cache_info.json')
NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0)

from coraline.crashlog import CrashLog
CRASH = CrashLog(APPDIR, f'{APP_NAME} {APP_VERSION}')   # crash_log.txt, kept between runs


# ============================================================================ helpers

def missing_dependencies():
    missing = []
    for mod, pip in (('numpy', 'numpy'), ('PIL', 'Pillow')):
        try:
            __import__(mod)
        except ImportError:
            missing.append(pip)
    return missing


def is_game_root(p):
    return all(os.path.isfile(os.path.join(p, m)) for m in MARKERS)


def find_game_root(path):
    """The folder holding global/ and the l_xxxx level folders, searched a few levels down."""
    if not path or not os.path.isdir(path):
        return None
    path = os.path.abspath(path)
    if is_game_root(path):
        return path
    for dirpath, dirnames, _ in os.walk(path):
        if dirpath[len(path):].count(os.sep) >= 3:
            dirnames[:] = []
            continue
        if is_game_root(dirpath):
            return dirpath
    return None


def game_title(root):
    try:
        from coraline.nintendo import imet_banner
        titles, _ = imet_banner(open(os.path.join(root, 'opening.bnr'), 'rb').read())
        return titles.get('english') or next(iter(titles.values()), None)
    except Exception:
        return None


def game_id(root):
    h = hashlib.sha1()
    for m in MARKERS:
        st = os.stat(os.path.join(root, m))
        h.update(f'{m}:{st.st_size}'.encode())
    levels = sorted(d for d in os.listdir(root) if d.startswith('l_'))
    h.update(','.join(levels).encode())
    return h.hexdigest()[:12]


def folder_size(p):
    total = 0
    for dp, _, fs in os.walk(p):
        for f in fs:
            try:
                total += os.path.getsize(os.path.join(dp, f))
            except OSError:
                pass
    return total


def fmt_size(n):
    return f'{n / 1e9:.1f} GB' if n >= 1e9 else f'{n / 1e6:.0f} MB'


def free_space(p):
    while p and not os.path.exists(p):
        p = os.path.dirname(p)
    try:
        return shutil.disk_usage(p).free
    except Exception:
        return None


def kill_tree(pid):
    if os.name == 'nt':
        subprocess.run(['taskkill', '/PID', str(pid), '/T', '/F'], capture_output=True, creationflags=NO_WINDOW)
    else:
        try:
            os.kill(pid, 9)
        except OSError:
            pass


def open_path(p):
    if os.name == 'nt':
        os.startfile(p)
    else:
        subprocess.Popen(['xdg-open', p])


def load_settings():
    try:
        return json.load(open(os.path.join(APPDIR, 'settings.json'), encoding='utf-8'))
    except Exception:
        return {}


def save_settings(s):
    try:
        os.makedirs(APPDIR, exist_ok=True)
        with open(os.path.join(APPDIR, 'settings.json'), 'w', encoding='utf-8') as f:
            json.dump(s, f, indent=1)
    except OSError:
        pass


def converter_cmd(name, args):
    if FROZEN:
        return [sys.executable, '--run-converter', name] + args
    return [sys.executable, '-I', os.path.join(HERE, f'convert_{name}.py')] + args


def run_converter(name, args):
    """Entry point of a converter child process inside the exe."""
    for s in ('stdout', 'stderr'):
        if getattr(sys, s) is None:
            setattr(sys, s, open(os.devnull, 'w'))
        else:
            try:
                getattr(sys, s).reconfigure(encoding='utf-8', line_buffering=True)
            except Exception:
                pass
    sys.argv = [f'convert_{name}'] + args
    if name == 'assets':
        import convert_assets as mod
    else:
        import convert_media as mod
    mod.main()


# ============================================================================ conversion job

class Job:
    """Runs the converters in the background and tracks progress for /api/status."""
    STAGES = [('assets', 'Levels, characters, animations, scenes and textures'),
              ('skies', 'Skies'),              # part of 'assets'; run alone on files converted before 1.1.2
              ('media', 'Audio and system files'),
              ('video', 'Movies')]

    def __init__(self, game, cache, video=True):
        self.game, self.cache, self.video = game, cache, video
        self.state = 'idle'            # idle | running | ready | stopped | error
        self.stage = None
        self.done, self.total = 0, 1
        self.stages_done = []
        self.todo = []
        self.log = []
        self.error = None
        self.started = None
        self.proc = None
        self.cancelled = False
        self.lock = threading.Lock()
        st = self.read_stamp()
        if st:
            self.stages_done = list(st.get('stages', []))

    def wanted(self):
        return ['assets', 'skies', 'media'] + (['video'] if self.video else [])

    def remaining(self):
        return [s for s in self.wanted() if s not in self.stages_done
                and not (s == 'skies' and 'assets' not in self.stages_done)]

    def bytes_needed(self):
        return sum(STAGE_SIZE[s] for s in self.remaining())

    def status(self):
        with self.lock:
            return {'state': self.state, 'stage': self.stage, 'stageLabel': dict(self.STAGES).get(self.stage),
                    'stageIndex': (self.todo.index(self.stage) + 1) if self.stage in self.todo else 0,
                    'stageCount': len(self.todo),
                    'done': self.done, 'total': self.total, 'stagesDone': list(self.stages_done),
                    'assetsReady': 'assets' in self.stages_done and not self.adding_skies(), 'video': self.video,
                    'log': self.log[-8:], 'error': self.error,
                    'elapsed': round(time.time() - self.started, 1) if self.started else 0,
                    'game': self.game, 'cache': self.cache}

    def adding_skies(self):
        return self.state == 'running' and 'skies' in self.todo and 'skies' not in self.stages_done

    def stamp_path(self):
        return os.path.join(self.cache, 'cache_info.json')

    def read_stamp(self):
        try:
            s = json.load(open(self.stamp_path(), encoding='utf-8'))
            return s if s.get('version') == CONVERTER_VERSION else None
        except Exception:
            return None

    def write_stamp(self):
        s = {'version': CONVERTER_VERSION, 'game': self.game, 'stages': self.stages_done, 'time': time.ctime()}
        with open(self.stamp_path(), 'w', encoding='utf-8') as f:
            json.dump(s, f, indent=1)

    def clear_outputs(self):
        """Removes what the converters wrote (and nothing else) from the cache folder."""
        for name in OUTPUTS:
            p = os.path.join(self.cache, name)
            if os.path.isdir(p):
                shutil.rmtree(p, ignore_errors=True)
            elif os.path.isfile(p):
                os.remove(p)
        self.stages_done = []
        try:
            os.rmdir(self.cache)               # only if now empty
        except OSError:
            pass

    def start(self, rebuild=False):
        if self.state == 'running':
            return
        if rebuild:
            self.clear_outputs()
        os.makedirs(self.cache, exist_ok=True)
        todo = self.remaining()
        self.cancelled, self.error = False, None
        if not todo:
            self.state = 'ready'
            return
        self.todo = todo
        self.state = 'running'; self.started = time.time()
        threading.Thread(target=self.run, args=(todo,), daemon=True).start()

    def cancel(self):
        self.cancelled = True
        p = self.proc
        if p and p.poll() is None:
            kill_tree(p.pid)

    def run(self, todo):
        try:
            for stage in todo:
                self.run_stage(stage)
                with self.lock:
                    self.stages_done.append(stage)
                    if stage == 'assets': self.stages_done.append('skies')
                self.write_stamp()
            with self.lock:
                self.state, self.stage = 'ready', None
        except Exception as e:
            with self.lock:
                if self.cancelled:
                    self.state = 'ready' if all(s in self.stages_done for s in ('assets', 'media')) else 'stopped'
                else:
                    self.state, self.error = 'error', str(e)
                self.stage = None
            self.write_log(f'stopped: {e}' if self.cancelled else traceback.format_exc())
            if not self.cancelled:
                CRASH.add('The conversion failed', traceback.format_exc() + '\nLast lines of the converter:\n' + '\n'.join(self.log[-20:]))

    def write_log(self, line):
        try:
            with open(LOG_PATH, 'a', encoding='utf-8') as f:
                f.write(f'{time.strftime("%H:%M:%S")} {line}\n')
        except OSError:
            pass

    def run_stage(self, stage):
        levels = len([d for d in os.listdir(self.game) if d.startswith('l_') and os.path.isdir(os.path.join(self.game, d))])
        counts = {'chars': 44, 'libs': 36}                    # refined from the converter's own output below
        if stage == 'assets':
            cmd = converter_cmd('assets', [self.game, self.cache])
            total = 3 * levels + 1 + counts['chars'] + counts['libs']
        elif stage == 'skies':
            cmd = converter_cmd('assets', [self.game, self.cache, '--only', 'skies'])
            total = levels
        elif stage == 'media':
            cmd = converter_cmd('media', [self.game, self.cache, '--only', 'audio,system'])
            total = 1 + sum(1 for _ in self.fsb_banks())
        else:
            cmd = converter_cmd('media', [self.game, self.cache, '--only', 'video'])
            total = sum(len([f for f in fs if f.lower().endswith('.thp')]) for _, _, fs in os.walk(self.game))
        with self.lock:
            self.stage, self.done, self.total = stage, 0, max(1, total)
        self.write_log(f'--- {stage}: {" ".join(cmd)}')
        env = dict(os.environ, PYTHONUNBUFFERED='1', PYTHONIOENCODING='utf-8')
        self.proc = p = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                         text=True, encoding='utf-8', errors='replace', env=env, cwd=HERE,
                                         creationflags=NO_WINDOW)
        for line in p.stdout:
            line = line.rstrip()
            if not line: continue
            self.write_log(line)
            with self.lock:
                self.log.append(line)
                m = re.match(r'(\d+) characters, (\d+) with', line)
                if m: counts['chars'] = int(m.group(2))
                m = re.match(r'\d+ animations; assigned: (.*)', line)
                if m: counts['libs'] = len(m.group(1).split(','))
                if stage == 'assets':
                    self.total = 3 * levels + 1 + counts['chars'] + counts['libs']
                if re.match(r'(textures|level|skies|character|animations|scenes|audio|video|system files) ', line):
                    self.done = min(self.total, self.done + 1)
                if line.startswith('FAILED'):
                    self.log.append('(a part failed; the rest continues)')
        if p.wait() != 0 or self.cancelled:
            raise RuntimeError(f'{stage} conversion failed (exit {p.returncode}); last output: ' + ' | '.join(self.log[-3:]))

    def fsb_banks(self):
        for dp, _, fs in os.walk(self.game):
            for f in fs:
                if f.endswith(('.wii', '.fsb')):
                    p = os.path.join(dp, f)
                    try:
                        with open(p, 'rb') as fh:
                            if fh.read(4) == b'FSB4': yield p
                    except OSError:
                        pass


# ============================================================================ controller (server + current game)

class Controller:
    def __init__(self, port, video=True, cache_override=None, cache_root=None):
        from coraline.webserver import make_server
        self.video, self.cache_override, self.cache_root = video, cache_override, cache_root
        self.job, self.game, self.title = None, None, None
        self.generation = int(time.time() * 1000)
        self.srv, self.port = make_server(port, [('/viewer', VIEWER_DIR), ('/converted', os.path.join(APPDIR, '.none'))],
                                          status=self.status, crash=CRASH.page_message)
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    @property
    def url(self):
        return f'http://127.0.0.1:{self.port}/viewer/index.html'

    def cache_for(self, game):
        if self.cache_override:
            return os.path.abspath(self.cache_override)
        return os.path.join(self.cache_root or APPDIR, game_id(game))

    def set_game(self, game, rebuild=False):
        if self.job:
            self.job.cancel()
        self.game, self.title = game, game_title(game)
        cache = self.cache_for(game)
        self.srv.RequestHandlerClass.mounts = sorted([('/viewer', VIEWER_DIR), ('/converted', cache)], key=lambda m: -len(m[0]))
        self.job = Job(game, cache, video=self.video)
        self.generation += 1
        self.job.start(rebuild=rebuild)
        return self.job

    def set_video(self, v):
        self.video = v
        j = self.job
        if not j:
            return
        j.video = v
        if v and j.state in ('ready', 'stopped'):
            j.start()
        elif not v and j.state == 'running' and j.stage == 'video':
            j.cancel()

    def status(self):
        s = self.job.status() if self.job else {'state': 'nogame', 'assetsReady': False, 'log': [], 'done': 0, 'total': 1}
        s['generation'] = self.generation
        s['app'] = APP_NAME
        return s

    def write_instance(self):
        try:
            os.makedirs(APPDIR, exist_ok=True)
            with open(os.path.join(APPDIR, 'instance.json'), 'w') as f:
                json.dump({'pid': os.getpid(), 'port': self.port}, f)
        except OSError:
            pass

    def shutdown(self):
        CRASH.close()
        if self.job:
            self.job.cancel()
        try:
            p = os.path.join(APPDIR, 'instance.json')
            if json.load(open(p)).get('pid') == os.getpid():
                os.remove(p)
        except Exception:
            pass
        threading.Thread(target=self.srv.shutdown, daemon=True).start()


def running_instance():
    """The URL of a Coraline Viewer that is already running, if any."""
    import urllib.request
    try:
        inst = json.load(open(os.path.join(APPDIR, 'instance.json')))
        url = f'http://127.0.0.1:{inst["port"]}'
        with urllib.request.urlopen(url + '/api/status', timeout=1.5) as r:
            if json.load(r).get('app') == APP_NAME:
                return url + '/viewer/index.html'
    except Exception:
        pass
    return None


# ============================================================================ window

def run_gui(a):
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('CoralineViewer.App')
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass

    root = tk.Tk()
    root.withdraw()
    root.title(APP_NAME)
    if os.path.isfile(ICON):
        try: root.iconbitmap(default=ICON)
        except tk.TclError: pass

    def fail(msg):
        messagebox.showerror(APP_NAME, msg, parent=root)

    root.report_callback_exception = lambda *exc: (CRASH.exception('Error in the tool window', *exc),
                                                    fail('Something went wrong:\n\n' + str(exc[1]) + f'\n\nDetails are in {CRASH.path}'))

    missing = missing_dependencies()
    if missing:
        fail('Missing Python packages: ' + ', '.join(missing) + f'\n\nInstall them with:\n"{sys.executable}" -m pip install ' + ' '.join(missing))
        return 1

    existing = running_instance()
    if existing:
        webbrowser.open(existing)
        messagebox.showinfo(APP_NAME, f'{APP_NAME} is already running, so the viewer was opened in your browser.\n\n'
                                      'Look for its window on the taskbar to change the game folder or settings.', parent=root)
        return 0

    settings = load_settings()
    video = settings.get('video', True) and not a.no_video
    auto_open = settings.get('autoOpen', True) and not a.no_browser
    try:
        ctrl = Controller(a.port, video=video, cache_override=a.cache, cache_root=settings.get('cacheRoot'))
    except OSError as e:
        fail(f'Could not start the local web server: {e}')
        return 1
    ctrl.write_instance()
    CRASH.start(session=True)

    # ---------------------------------------------------------------- look
    style = ttk.Style(root)
    if 'vista' in style.theme_names():
        style.theme_use('vista')
    from tkinter import font as tkfont
    fam = 'Segoe UI' if os.name == 'nt' else tkfont.nametofont('TkDefaultFont').actual('family')
    for name in ('TkDefaultFont', 'TkTextFont', 'TkMenuFont'):
        try: tkfont.nametofont(name).configure(family=fam, size=10)
        except tk.TclError: pass
    base = (fam, 10)
    style.configure('Title.TLabel', font=(base[0], 16, 'bold'))
    style.configure('Dim.TLabel', foreground='#5f6368')
    style.configure('Head.TLabel', font=(base[0], 10, 'bold'))
    style.configure('Ok.TLabel', foreground='#1e7d32')
    style.configure('Bad.TLabel', foreground='#c62828')
    style.configure('Link.TLabel', foreground='#1a5fb4')
    style.configure('Big.TButton', font=(base[0], 10, 'bold'), padding=(14, 6))

    pad = dict(padx=16)
    main = ttk.Frame(root, padding=(0, 14, 0, 12))
    main.grid(sticky='nsew'); root.columnconfigure(0, weight=1); root.rowconfigure(0, weight=1)
    main.columnconfigure(0, weight=1)

    head = ttk.Frame(main); head.grid(row=0, column=0, sticky='ew', **pad)
    logo = None
    if os.path.isfile(ICON_PNG):
        try:
            logo = tk.PhotoImage(file=ICON_PNG)
            ttk.Label(head, image=logo).grid(row=0, column=0, rowspan=2, padx=(0, 12))
        except tk.TclError:
            pass
    ttk.Label(head, text=APP_NAME, style='Title.TLabel').grid(row=0, column=1, sticky='w')
    ttk.Label(head, text="Explore the Wii game's levels, cutscenes, characters, sounds and movies, and edit its levels.",
              style='Dim.TLabel').grid(row=1, column=1, sticky='w')

    ttk.Separator(main).grid(row=1, column=0, sticky='ew', pady=12)

    # game folder
    gf = ttk.Frame(main); gf.grid(row=2, column=0, sticky='ew', **pad); gf.columnconfigure(0, weight=1)
    ttk.Label(gf, text='Game folder', style='Head.TLabel').grid(row=0, column=0, sticky='w')
    game_var = tk.StringVar(value='No folder chosen yet')
    game_entry = ttk.Entry(gf, textvariable=game_var, state='readonly')
    game_entry.grid(row=1, column=0, sticky='ew', pady=(4, 0), ipady=2)
    choose_btn = ttk.Button(gf, text='Choose…')
    choose_btn.grid(row=1, column=1, padx=(8, 0), pady=(4, 0))
    game_note = ttk.Label(gf, text='', style='Dim.TLabel', wraplength=520, justify='left')
    game_note.grid(row=2, column=0, columnspan=2, sticky='w', pady=(4, 0))

    # status
    sf = ttk.Frame(main); sf.grid(row=3, column=0, sticky='ew', pady=(14, 0), **pad); sf.columnconfigure(0, weight=1)
    ttk.Label(sf, text='Status', style='Head.TLabel').grid(row=0, column=0, sticky='w')
    status_lbl = ttk.Label(sf, text='', wraplength=520, justify='left')
    status_lbl.grid(row=1, column=0, columnspan=2, sticky='w', pady=(4, 0))
    bar = ttk.Progressbar(sf, mode='determinate', maximum=1000)
    bar.grid(row=2, column=0, sticky='ew', pady=(6, 0))
    pct_lbl = ttk.Label(sf, text='', style='Dim.TLabel', width=5, anchor='e')
    pct_lbl.grid(row=2, column=1, padx=(8, 0), pady=(6, 0))
    detail_lbl = ttk.Label(sf, text='', style='Dim.TLabel', wraplength=520, justify='left')
    detail_lbl.grid(row=3, column=0, columnspan=2, sticky='w', pady=(6, 0))

    # buttons
    bf = ttk.Frame(main); bf.grid(row=4, column=0, sticky='ew', pady=(16, 0), **pad); bf.columnconfigure(3, weight=1)
    primary = ttk.Button(bf, text='Open viewer', style='Big.TButton')
    primary.grid(row=0, column=0)
    editor_btn = ttk.Button(bf, text='Level editor', command=lambda: open_editor())
    editor_btn.grid(row=0, column=1, padx=(8, 0))
    video_var = tk.BooleanVar(value=video)
    ttk.Checkbutton(bf, text='Include movies (1.9 GB)', variable=video_var,
                    command=lambda: on_video()).grid(row=0, column=2, padx=(16, 0))
    more = ttk.Menubutton(bf, text='More')
    more.grid(row=0, column=4)
    menu = tk.Menu(more, tearoff=False); more['menu'] = menu
    auto_var = tk.BooleanVar(value=settings.get('autoOpen', True))

    ttk.Separator(main).grid(row=5, column=0, sticky='ew', pady=(14, 8))
    foot = ttk.Frame(main); foot.grid(row=6, column=0, sticky='ew', **pad); foot.columnconfigure(1, weight=1)
    link = ttk.Label(foot, text=f'http://127.0.0.1:{ctrl.port}/', style='Link.TLabel', cursor='hand2')
    link.grid(row=0, column=0, sticky='w')
    link.bind('<Button-1>', lambda e: webbrowser.open(ctrl.url))
    ttk.Label(foot, text='Keep this window open while you use the viewer.', style='Dim.TLabel').grid(row=0, column=1, sticky='e')

    # ---------------------------------------------------------------- behaviour
    ui = {'opened': False, 'last': None, 'readySize': None}
    editor = {'svc': None}

    def open_editor():
        """The level editor runs in this process: its own local server, opened in an app window."""
        if not ctrl.game:
            choose()
            if not ctrl.game:
                return
        if editor['svc'] is None:
            from level_editor import EditorService
            try:
                editor['svc'] = EditorService(root, port=a.port + 25, appdir=os.path.join(APPDIR, 'editor'))
            except OSError as e:
                fail(f'Could not start the level editor: {e}')
                return
        if editor['svc'].backend.game != ctrl.game:
            editor['svc'].set_game(ctrl.game)
        editor['svc'].open()

    def remember(**kw):
        settings.update(kw); save_settings(settings)

    def check_space(job):
        need, free = job.bytes_needed(), free_space(job.cache)
        if need and free is not None and free < need * 1.1:
            return messagebox.askyesno(APP_NAME, f'The converted files need about {fmt_size(need)}, but the drive holding\n{job.cache}\n'
                                                 f'has only {fmt_size(free)} free.\n\nTry anyway?' +
                                                 ('\n\nTip: untick "Include movies" to save 1.9 GB, or choose another location under More.'
                                                  if job.video else ''), icon='warning', parent=root)
        return True

    def start_game(path, rebuild=False, quiet=False):
        game = find_game_root(path)
        if not game:
            if not quiet:
                fail(f'The Coraline game files were not found in\n{path}\n\n'
                     'Choose the folder you extracted the disc to: the one containing "global" and level folders '
                     'such as "l_d1nw" (or a folder above it).')
            return False
        title = game_title(game)
        if title and 'coraline' not in title.lower() and not quiet:
            if not messagebox.askyesno(APP_NAME, f'This disc is titled "{title}", not Coraline.\n\nTry it anyway?', parent=root):
                return False
        probe = Job(game, ctrl.cache_for(game), video=ctrl.video)
        if probe.remaining() and not rebuild and not quiet and not check_space(probe):
            return False
        ctrl.set_game(game, rebuild=rebuild)
        if editor['svc'] is not None:
            editor['svc'].set_game(game)
        remember(game=game)
        game_var.set(game)
        game_note.configure(text=f'✓ {ctrl.title or "Coraline"} found', style='Ok.TLabel')
        choose_btn.configure(text='Change…')
        ui['readySize'] = None
        if auto_var.get() and not a.no_browser and not ui['opened']:
            ui['opened'] = True
            root.after(600, lambda: webbrowser.open(ctrl.url))
        return True

    def choose():
        init = settings.get('game') or os.path.expanduser('~')
        p = filedialog.askdirectory(parent=root, title='Choose your extracted Coraline (Wii) game folder',
                                    initialdir=init if os.path.isdir(init) else None, mustexist=True)
        if p:
            start_game(os.path.normpath(p))

    def on_primary():
        j = ctrl.job
        if not j:
            choose()
        elif j.state in ('idle', 'stopped', 'error') and not j.status()['assetsReady']:
            if check_space(j):
                j.start()
        else:
            webbrowser.open(ctrl.url)

    def on_video():
        v = video_var.get()
        remember(video=v)
        if v and ctrl.job and ctrl.job.remaining() == ['video'] and not check_space(Job(ctrl.game, ctrl.job.cache, True)):
            video_var.set(False); remember(video=False); return
        ctrl.set_video(v)

    def rebuild():
        if not ctrl.job: return
        if messagebox.askyesno(APP_NAME, 'Delete the converted files and convert the game again from scratch?', parent=root):
            start_game(ctrl.game, rebuild=True)

    def delete_cache():
        j = ctrl.job
        if not j: return
        size = folder_size(j.cache) if os.path.isdir(j.cache) else 0
        if not messagebox.askyesno(APP_NAME, f'Delete the converted files ({fmt_size(size)}) in\n{j.cache}?\n\n'
                                             'Your game folder is not touched. You can convert again at any time.',
                                   icon='warning', parent=root):
            return
        j.cancel()
        for _ in range(50):
            if j.state != 'running': break
            time.sleep(0.1)
        j.clear_outputs()
        j.state = 'idle'
        ctrl.generation += 1
        ui['readySize'] = None

    def change_location():
        p = filedialog.askdirectory(parent=root, title='Choose where to keep the converted files', mustexist=True)
        if not p: return
        p = os.path.join(os.path.normpath(p), 'CoralineViewer')
        ctrl.cache_root, ctrl.cache_override = p, None
        remember(cacheRoot=p)
        if ctrl.game:
            start_game(ctrl.game)
        messagebox.showinfo(APP_NAME, f'Converted files will now be kept in\n{p}\n\n'
                                      'Files converted earlier are not moved; delete them from the old location if you no longer need them.', parent=root)

    def open_folder():
        if ctrl.job and os.path.isdir(ctrl.job.cache):
            open_path(ctrl.job.cache)
        else:
            open_path(APPDIR) if os.path.isdir(APPDIR) else None

    def open_log():
        if os.path.isfile(LOG_PATH):
            open_path(LOG_PATH)
        else:
            messagebox.showinfo(APP_NAME, 'Nothing has been logged yet.', parent=root)

    def open_crash_log():
        if os.path.isfile(CRASH.path):
            open_path(CRASH.path)
        else:
            messagebox.showinfo(APP_NAME, 'No crashes have been recorded.', parent=root)

    def about():
        messagebox.showinfo(f'About {APP_NAME}', f'{APP_NAME} {APP_VERSION}\n\n'
                            'A fan-made viewer and level editor for the Wii game Coraline. It reads your own extracted copy of the disc, '
                            'converts it for viewing in your browser, and writes level edits only to a copy or a Riivolution patch. '
                            'No game files are included.\n\n'
                            'Not affiliated with or endorsed by the game\'s publishers or the film\'s studio.\n\n'
                            '3D rendering uses three.js (MIT licence).', parent=root)

    menu.add_command(label='Open the viewer in the browser', command=lambda: webbrowser.open(ctrl.url))
    menu.add_command(label='Open the level editor', command=open_editor)
    menu.add_command(label='Open the converted files folder', command=open_folder)
    menu.add_separator()
    menu.add_command(label='Convert again from scratch…', command=rebuild)
    menu.add_command(label='Delete the converted files…', command=delete_cache)
    menu.add_command(label='Keep converted files somewhere else…', command=change_location)
    menu.add_separator()
    menu.add_checkbutton(label='Open the viewer when the app starts', variable=auto_var,
                         command=lambda: remember(autoOpen=auto_var.get()))
    menu.add_command(label='Open the log', command=open_log)
    menu.add_command(label='Open the crash log', command=open_crash_log)
    menu.add_command(label=f'About {APP_NAME}', command=about)
    choose_btn.configure(command=choose)
    primary.configure(command=on_primary)

    def refresh():
        s = ctrl.status()
        st = s['state']
        if st == 'nogame':
            status_lbl.configure(text='Choose your extracted copy of the game to begin.', style='TLabel')
            detail_lbl.configure(text='To extract it with the Dolphin emulator: right-click Coraline in the game list, choose Properties, '
                                      'open the Filesystem tab, right-click the disc and choose "Extract Entire Disc…".')
            bar.configure(value=0); pct_lbl.configure(text='')
            primary.configure(text='Choose game folder…')
        elif st == 'running':
            frac = s['done'] / max(1, s['total'])
            label = s.get('stageLabel') or 'Starting'
            step = f' (step {s["stageIndex"]} of {s["stageCount"]})' if s.get('stageCount', 0) > 1 else ''
            status_lbl.configure(text=f'Converting: {label}{step}', style='TLabel')
            bar.configure(value=1000 * frac); pct_lbl.configure(text=f'{100 * frac:.0f}%')
            if s['assetsReady']:
                detail_lbl.configure(text='Levels, characters and cutscenes are ready to view. '
                                          f'{"Movies are" if s["stage"] == "video" else "Sounds and movies are"} still converting in the background.')
            elif 'assets' in s['stagesDone']:
                detail_lbl.configure(text='Adding the skies that are new in this version to your converted files. This takes a few seconds.')
            else:
                detail_lbl.configure(text='This happens once and takes about two minutes. You can open the viewer now; '
                                          'it shows the progress and starts as soon as the levels are ready.')
            primary.configure(text='Open viewer')
        elif st == 'ready':
            if ui['readySize'] is None:
                ui['readySize'] = ''
                def measure(cache=s['cache']):
                    ui['readySize'] = fmt_size(folder_size(cache))
                threading.Thread(target=measure, daemon=True).start()
            status_lbl.configure(text='Ready.' + ('' if s.get('video') or 'video' in s['stagesDone'] else ' (Movies were skipped.)'),
                                 style='Ok.TLabel')
            bar.configure(value=1000); pct_lbl.configure(text='')
            detail_lbl.configure(text='Everything is converted. Open the viewer to explore'
                                      + (f' ({ui["readySize"]} of converted files).' if ui['readySize'] else '.'))
            primary.configure(text='Open viewer')
        elif st == 'error':
            status_lbl.configure(text='Conversion failed: ' + (s.get('error') or '')[:300], style='Bad.TLabel')
            detail_lbl.configure(text='Choose "Open the log" under More for the details, or try "Convert again from scratch".')
            pct_lbl.configure(text='')
            primary.configure(text='Open viewer' if s['assetsReady'] else 'Try again')
        else:   # idle / stopped
            status_lbl.configure(text='Not converted yet.' if st == 'idle' else 'Conversion stopped.', style='TLabel')
            detail_lbl.configure(text='Choose Convert to prepare the game for viewing (about two minutes).'
                                 if not s['assetsReady'] else 'Levels and characters are ready; sounds or movies are not converted.')
            bar.configure(value=0); pct_lbl.configure(text='')
            primary.configure(text='Open viewer' if s['assetsReady'] else 'Convert')
        root.after(400, refresh)

    def on_close():
        j = ctrl.job
        if j and j.state == 'running':
            if not messagebox.askyesno(APP_NAME, 'The game is still being converted.\n\nQuit anyway? '
                                                 'Next time it continues from the last finished step.', parent=root):
                return
        ctrl.shutdown()
        if editor['svc'] is not None:
            editor['svc'].shutdown()
        root.destroy()

    root.protocol('WM_DELETE_WINDOW', on_close)
    try:
        os.makedirs(APPDIR, exist_ok=True)
        open(LOG_PATH, 'w', encoding='utf-8').write(f'{APP_NAME} {APP_VERSION} started {time.ctime()}\n')
    except OSError:
        pass

    refresh()
    root.update_idletasks()
    w, h = max(600, main.winfo_reqwidth()), main.winfo_reqheight() + 20
    root.minsize(w, h)
    root.geometry(f'{w}x{h}+{(root.winfo_screenwidth() - w) // 2}+{(root.winfo_screenheight() - h) // 3}')
    root.deiconify()

    first = a.game or settings.get('game')
    if first:
        root.after(100, lambda: start_game(first, rebuild=a.rebuild, quiet=not a.game))
    if a.editor:
        root.after(400, open_editor)
    root.mainloop()
    return 0


# ============================================================================ console mode

def run_headless(a):
    missing = missing_dependencies()
    if missing:
        print('Missing Python packages: ' + ', '.join(missing))
        print(f'Install them with:  "{sys.executable}" -m pip install ' + ' '.join(missing))
        return 1
    src = a.game
    if not src:
        try:
            src = input('Path to the extracted game folder: ').strip().strip('"')
        except EOFError:
            src = None
    if not src:
        print('No game folder given.'); return 1
    game = find_game_root(src)
    if not game:
        print(f'Could not find the game files under {src}.\n'
              'Point it at the extracted disc (the folder that contains "global" and the "l_d1ow"-style level folders).')
        return 1
    ctrl = Controller(a.port, video=not a.no_video, cache_override=a.cache, cache_root=load_settings().get('cacheRoot'))
    ctrl.write_instance()
    CRASH.start()                               # no session file: closing the console window is the normal way out
    job = ctrl.set_game(game, rebuild=a.rebuild)
    print(f'Game:  {game}' + (f'  ({ctrl.title})' if ctrl.title else ''))
    print(f'Cache: {job.cache}')
    print(('Converting on first run; progress is shown in the viewer.\n' if job.state == 'running' else '') +
          f'Viewer: {ctrl.url}\nClose this window (or press Ctrl+C) to stop.', flush=True)
    if not a.no_browser:
        webbrowser.open(ctrl.url)
    last = None
    try:
        while True:
            s = job.status()
            msg = (f'[{s["stage"]}] {s["done"]}/{s["total"]}' if s['state'] == 'running' else s['state'])
            if msg != last:
                print(msg + (f' - {s["error"]}' if s['error'] else ''), flush=True); last = msg
            time.sleep(1)
    except KeyboardInterrupt:
        ctrl.shutdown()
    return 0


def main():
    multiprocessing.freeze_support()             # converter worker processes inside the exe
    if len(sys.argv) > 2 and sys.argv[1] == '--run-converter':
        run_converter(sys.argv[2], sys.argv[3:])
        return
    for s in ('stdout', 'stderr'):               # the windowed exe has no console
        if getattr(sys, s) is None:
            setattr(sys, s, open(os.devnull, 'w'))
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('game', nargs='?')
    ap.add_argument('--cache'); ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--no-video', action='store_true'); ap.add_argument('--rebuild', action='store_true')
    ap.add_argument('--no-browser', action='store_true'); ap.add_argument('--headless', action='store_true')
    ap.add_argument('--editor', action='store_true')
    a = ap.parse_args()
    if a.headless:
        sys.exit(run_headless(a))
    try:
        import tkinter  # noqa: F401
    except ImportError:
        sys.exit(run_headless(a))
    sys.exit(run_gui(a))


if __name__ == '__main__':
    main()
