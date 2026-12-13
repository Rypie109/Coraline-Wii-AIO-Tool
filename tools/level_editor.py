"""Coraline (Wii) Level Editor: move, rotate and hide the objects placed in the game's levels.

Part of the Coraline Wii AIO Tool: the main app (coraline_app.py) hosts it through EditorService and
opens it from its window. It also runs on its own:

usage: python -I level_editor.py [game folder] [--port N] [--browser]

  game folder   the extracted disc (Dolphin "Extract Entire Disc" output, its files/ folder, or any folder
                that contains global/global.wii). Without it, the last folder used is opened, or the
                window asks for one.
  --browser     open the editor in the default browser instead of its own window

A small window manages the game folder; the editor itself is a 3D page shown in its own app window
(Microsoft Edge in app mode). The game folder is only read. Edits are exported either into another
extracted copy of the disc (for Dolphin / a WBFS) or as a Riivolution patch.
"""
import os, sys, json, time, shutil, hashlib, threading, subprocess, argparse, traceback, webbrowser, queue
import urllib.parse
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

FROZEN = getattr(sys, 'frozen', False)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = getattr(sys, '_MEIPASS', None) or os.path.dirname(HERE)
WEB = os.path.join(ROOT, 'viewer')
ICON = os.path.join(ROOT, 'viewer', 'icon.ico')
if not FROZEN:
    sys.path.insert(0, HERE)

APP_NAME = 'Coraline Level Editor'
APP_VERSION = '1.0.0'
CONVERTER_VERSION = 1
APPDIR = os.path.join(os.environ.get('LOCALAPPDATA') or os.path.expanduser('~'), 'CoralineLevelEditor')
LOG_PATH = os.path.join(APPDIR, 'log.txt')
MARKERS = ('global/global.wii', 'global/scripts/char.ddf', 'global/a_strm_s.wii')
EDITABLE_LEVELS = ['l_d1nw', 'l_d1ow', 'l_d2nw', 'l_d2ow', 'l_d2dw', 'l_d3nw', 'l_d3ow', 'l_d3dw',
                   'l_d4nw', 'l_d4ow', 'l_d4dw', 'l_titl', 'l_cred']


def use_appdir(path):
    """Keeps the editor's settings, log, conversions and window profile under path."""
    global APPDIR, LOG_PATH
    APPDIR, LOG_PATH = path, os.path.join(path, 'log.txt')


def log(msg):
    try:
        os.makedirs(APPDIR, exist_ok=True)
        with open(LOG_PATH, 'a', encoding='utf-8') as f:
            f.write(time.strftime('%Y-%m-%d %H:%M:%S ') + msg.rstrip() + '\n')
    except OSError:
        pass


# ---------------------------------------------------------------------------------------- game folder
def is_game_root(p):
    return all(os.path.isfile(os.path.join(p, m)) for m in MARKERS)


def find_game_root(path):
    if not path or not os.path.isdir(path):
        return None
    path = os.path.abspath(path)
    if is_game_root(path):
        return path
    for dp, dns, _ in os.walk(path):
        if dp[len(path):].count(os.sep) >= 3:
            dns[:] = []
            continue
        if is_game_root(dp):
            return dp
    return None


def game_id(root):
    h = hashlib.sha1()
    for m in MARKERS:
        h.update(f'{m}:{os.path.getsize(os.path.join(root, m))}'.encode())
    return h.hexdigest()[:12]


def load_settings():
    try:
        return json.load(open(os.path.join(APPDIR, 'settings.json'), encoding='utf-8'))
    except Exception:
        return {}


def save_settings(s):
    try:
        os.makedirs(APPDIR, exist_ok=True)
        json.dump(s, open(os.path.join(APPDIR, 'settings.json'), 'w', encoding='utf-8'), indent=1)
    except OSError:
        pass


def find_wit():
    for p in (shutil.which('wit'), r'C:\Program Files\Wiimm\WIT\wit.exe', r'C:\Program Files (x86)\Wiimm\WIT\wit.exe'):
        if p and os.path.isfile(p):
            return p
    return None


def find_edge():
    for p in (shutil.which('msedge'),
              os.path.expandvars(r'%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe'),
              os.path.expandvars(r'%ProgramFiles%\Microsoft\Edge\Application\msedge.exe'),
              shutil.which('chrome'),
              os.path.expandvars(r'%ProgramFiles%\Google\Chrome\Application\chrome.exe'),
              os.path.expandvars(r'%LocalAppData%\Google\Chrome\Application\chrome.exe')):
        if p and os.path.isfile(p):
            return p
    return None


# ---------------------------------------------------------------------------------------- the editor's backend
class Backend:
    def __init__(self, ui_call):
        self.ui_call = ui_call            # runs a function on the window's thread and returns its result
        self.game = None
        self.cache = None
        self.levels = {}                  # level id -> coraline.leveledit.Level
        self.lock = threading.Lock()
        self.convert_locks = {}

    def set_game(self, root):
        self.game = root
        self.cache = os.path.join(APPDIR, game_id(root))
        self.levels.clear()
        os.makedirs(os.path.join(self.cache, 'levels'), exist_ok=True)

    def level_titles(self):
        from convert_assets import LEVEL_TITLES
        return [{'id': lv, 'title': LEVEL_TITLES.get(lv, lv),
                 'ready': os.path.isfile(self.glb_path(lv))}
                for lv in EDITABLE_LEVELS if os.path.isdir(os.path.join(self.game, lv))]

    def glb_path(self, lv):
        return os.path.join(self.cache, 'levels', f'{lv}.glb')

    def level(self, lv):
        from coraline.leveledit import Level
        with self.lock:
            if lv not in self.levels:
                self.levels[lv] = Level(self.game, lv)
            return self.levels[lv]

    def open_level(self, lv):
        if lv not in EDITABLE_LEVELS or not os.path.isdir(os.path.join(self.game, lv)):
            raise ValueError(f'unknown level {lv}')
        lock = self.convert_locks.setdefault(lv, threading.Lock())
        with lock:
            stamp = os.path.join(self.cache, 'levels', f'{lv}.version')
            ok = os.path.isfile(self.glb_path(lv)) and os.path.isfile(stamp) and \
                open(stamp).read().strip() == str(CONVERTER_VERSION)
            if not ok:
                import convert_assets as ca
                ca.convert_level(self.game, self.cache, lv)
                open(stamp, 'w').write(str(CONVERTER_VERSION))
        return {'glb': f'/cache/levels/{lv}.glb?v={int(os.path.getmtime(self.glb_path(lv)))}',
                'objects': self.level(lv).info()}

    def export(self, req):
        from coraline.leveledit import export_to_folder, export_riivolution
        lv, edits, mode, target = req['level'], req.get('edits') or {}, req['mode'], req.get('target') or ''
        if not edits:
            raise ValueError('there are no edits to export')
        L = self.level(lv)
        changed, report = L.build(edits)
        if mode == 'folder':
            files_root = find_files_folder(target)
            if not files_root:
                raise ValueError('pick an extracted Coraline disc (a folder with files\\global\\global.wii) to write into')
            if os.path.normcase(os.path.abspath(files_root)) == os.path.normcase(os.path.abspath(self.game)):
                raise ValueError('that is the game folder the editor reads from; export into a copy of the disc '
                                 '(for example the debug mod\'s CoralineDebug folder) so the originals stay intact')
            written = export_to_folder(L, changed, files_root)
            report.append(f'wrote {len(written)} files into {os.path.join(files_root, lv)}')
            if req.get('wbfs'):
                disc = os.path.dirname(files_root)
                if not os.path.isdir(os.path.join(disc, 'sys')):
                    raise ValueError('a WBFS needs the whole extracted disc (the folder with sys\\ and files\\)')
                wit = find_wit()
                if not wit:
                    raise ValueError("Wiimms ISO Tools (wit) was not found, so no WBFS was built")
                out = req['wbfs']
                subprocess.check_call([wit, 'copy', disc, out, '--wbfs', '--overwrite'],
                                      creationflags=getattr(subprocess, 'CREATE_NO_WINDOW', 0))
                report.append(f'built {out}')
        elif mode == 'riivolution':
            if not target:
                raise ValueError('pick a folder for the Riivolution patch (an SD card root or Dolphin\'s Load\\Riivolution)')
            os.makedirs(target, exist_ok=True)
            written = export_riivolution(L, changed, target)
            report.append(f'wrote the Riivolution patch to {target} ({len(written)} files for {lv})')
        else:
            raise ValueError(f'unknown export mode {mode}')
        log(f'export {lv} {mode} {target}: ' + '; '.join(report))
        return {'report': report}

    def pick(self, req):
        from tkinter import filedialog
        kind, title = req.get('kind'), req.get('title') or APP_NAME
        initial = req.get('initial') or ''
        d = initial if os.path.isdir(initial) else (os.path.dirname(initial) if initial else '')

        def ask():
            if kind == 'folder':
                return filedialog.askdirectory(title=title, initialdir=d or None, mustexist=False)
            ft = [('Level edit project', '*.cledit.json'), ('All files', '*.*')] if req.get('project') else \
                 [('WBFS image', '*.wbfs'), ('All files', '*.*')]
            ext = '.cledit.json' if req.get('project') else '.wbfs'
            if kind == 'save':
                return filedialog.asksaveasfilename(title=title, initialdir=d or None, defaultextension=ext, filetypes=ft,
                                                    initialfile=os.path.basename(initial) if initial and not os.path.isdir(initial) else '')
            return filedialog.askopenfilename(title=title, initialdir=d or None, filetypes=ft)
        return {'path': self.ui_call(ask) or ''}


def find_files_folder(path):
    """The files/ folder of an extracted disc given the disc folder, files/ itself or a game root."""
    if not path or not os.path.isdir(path):
        return None
    for p in (path, os.path.join(path, 'files'), os.path.join(path, 'DATA', 'files')):
        if is_game_root(p):
            return os.path.abspath(p)
    return find_game_root(path)


def make_handler(backend):
    class Handler(SimpleHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def end_headers(self):
            self.send_header('Cache-Control', 'no-store')
            super().end_headers()

        def translate_path(self, path):
            p = urllib.parse.unquote(urllib.parse.urlsplit(path).path)
            if p.startswith('/cache/') and backend.cache:
                base, rel = backend.cache, p[len('/cache/'):]
            elif p in ('/', '/index.html'):
                base, rel = os.path.join(WEB, 'editor'), 'index.html'
            else:
                base, rel = WEB, p.lstrip('/')
            base = os.path.abspath(base)
            full = os.path.abspath(os.path.join(base, rel.replace('/', os.sep)))
            if ':' in rel or os.path.commonpath([base, full]) != base:
                return os.path.join(WEB, '__nope__')
            return full

        def guess_type(self, path):
            if path.endswith('.js'):
                return 'text/javascript'
            if path.endswith('.glb'):
                return 'model/gltf-binary'
            return super().guess_type(path)

        def send_json(self, obj, code=200):
            data = json.dumps(obj).encode()
            self.send_response(code)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def trusted(self):
            """Only the editor page may use the API: the Host must be this server (no DNS rebinding) and the
            request must carry the editor's header, which other web sites can't send cross-origin."""
            port = self.server.server_address[1]
            host_ok = self.headers.get('Host') in (f'127.0.0.1:{port}', f'localhost:{port}')
            return host_ok and self.headers.get('X-Coraline-Editor') == '1'

        def do_GET(self):
            if self.path.startswith('/api/'):
                if not self.trusted():
                    return self.send_json({'error': 'forbidden'}, 403)
                if self.path.startswith('/api/state'):
                    return self.send_json(self.state())
                return self.send_json({'error': 'unknown request'}, 404)
            return super().do_GET()

        def state(self):
            s = load_settings()
            return {'app': APP_NAME, 'version': APP_VERSION, 'game': backend.game,
                    'levels': backend.level_titles() if backend.game else [],
                    'exportFolder': s.get('exportFolder', ''), 'riivoFolder': s.get('riivoFolder', ''),
                    'wbfs': s.get('wbfsPath', ''), 'wit': bool(find_wit())}

        def do_POST(self):
            if not self.trusted():
                return self.send_json({'error': 'forbidden'}, 403)
            try:
                n = int(self.headers.get('Content-Length') or 0)
                req = json.loads(self.rfile.read(n) or b'{}')
                route = urllib.parse.urlsplit(self.path).path
                if route == '/api/open-level':
                    return self.send_json(backend.open_level(req['level']))
                if route == '/api/export':
                    res = backend.export(req)
                    s = load_settings()
                    if req['mode'] == 'folder':
                        s['exportFolder'] = req.get('target', '')
                        if req.get('wbfs'): s['wbfsPath'] = req['wbfs']
                    else:
                        s['riivoFolder'] = req.get('target', '')
                    save_settings(s)
                    return self.send_json(res)
                if route == '/api/pick':
                    return self.send_json(backend.pick(req))
                if route == '/api/project/save':
                    with open(req['path'], 'w', encoding='utf-8') as f:
                        json.dump(req['project'], f, indent=1)
                    return self.send_json({'ok': True})
                if route == '/api/project/load':
                    return self.send_json({'project': json.load(open(req['path'], encoding='utf-8'))})
                return self.send_json({'error': 'unknown request'}, 404)
            except Exception as e:
                log(traceback.format_exc())
                return self.send_json({'error': str(e)}, 400)
    return Handler


def start_server(backend, port):
    for p in range(port, port + 30):
        try:
            srv = ThreadingHTTPServer(('127.0.0.1', p), make_handler(backend))
            break
        except OSError:
            continue
    else:
        raise OSError('no free local port for the editor')
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f'http://127.0.0.1:{srv.server_address[1]}/'


def open_editor_window(url, browser=False, never=False):
    if never:
        return
    exe = None if browser else find_edge()
    if exe:
        profile = os.path.join(APPDIR, 'window')
        subprocess.Popen([exe, f'--app={url}', f'--user-data-dir={profile}', '--no-first-run',
                          '--no-default-browser-check', '--window-size=1500,920'])
    else:
        webbrowser.open(url)


class TkCaller:
    """Runs functions (file dialogs) on a Tk window's thread for the server's threads, and waits for them."""

    def __init__(self, root):
        self.root, self.calls = root, queue.Queue()
        root.after(100, self.pump)

    def __call__(self, fn):
        done, box = threading.Event(), {}
        self.calls.put((fn, done, box))
        done.wait()
        if 'error' in box:
            raise box['error']
        return box.get('result')

    def pump(self):
        while not self.calls.empty():
            fn, done, box = self.calls.get()
            try:
                self.root.deiconify(); self.root.lift(); self.root.attributes('-topmost', True)
                box['result'] = fn()
            except Exception as e:
                box['error'] = e
            finally:
                try: self.root.attributes('-topmost', False)
                except Exception: pass
                done.set()
        self.root.after(100, self.pump)


class EditorService:
    """The editor's server, for a host app with a Tk window (coraline_app.py)."""

    def __init__(self, root, port=8790, appdir=None):
        if appdir:
            use_appdir(appdir)
        self.backend = Backend(TkCaller(root))
        self.srv, self.url = start_server(self.backend, port)

    def set_game(self, game):
        self.backend.set_game(game)

    def open(self, browser=False):
        open_editor_window(self.url, browser)

    def shutdown(self):
        threading.Thread(target=self.srv.shutdown, daemon=True).start()


# ---------------------------------------------------------------------------------------- window
def run(a):
    import tkinter as tk
    from tkinter import ttk, filedialog, messagebox
    if os.name == 'nt':
        try:
            import ctypes
            ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID('CoralineLevelEditor.App')
            ctypes.windll.shcore.SetProcessDpiAwareness(1)
        except Exception:
            pass
    root = tk.Tk()
    root.title(APP_NAME)
    if os.path.isfile(ICON):
        try: root.iconbitmap(default=ICON)
        except tk.TclError: pass
    backend = Backend(TkCaller(root))
    try:
        srv, url = start_server(backend, a.port)
    except OSError as e:
        messagebox.showerror(APP_NAME, f'Could not start the editor: {e}')
        return 1

    style = ttk.Style(root)
    if 'vista' in style.theme_names():
        style.theme_use('vista')
    style.configure('Title.TLabel', font=('Segoe UI', 15, 'bold'))
    style.configure('Dim.TLabel', foreground='#5f6368')
    style.configure('Big.TButton', font=('Segoe UI', 10, 'bold'), padding=(14, 6))
    main = ttk.Frame(root, padding=16)
    main.grid(sticky='nsew'); root.columnconfigure(0, weight=1); main.columnconfigure(0, weight=1)
    ttk.Label(main, text=APP_NAME, style='Title.TLabel').grid(row=0, column=0, sticky='w')
    ttk.Label(main, text="Move, rotate and hide the objects in Coraline's levels.", style='Dim.TLabel').grid(
        row=1, column=0, sticky='w', pady=(0, 12))
    gf = ttk.LabelFrame(main, text='Game folder (read only)', padding=10)
    gf.grid(row=2, column=0, sticky='ew'); gf.columnconfigure(0, weight=1)
    game_var = tk.StringVar(value='No folder chosen yet')
    ttk.Entry(gf, textvariable=game_var, state='readonly', width=70).grid(row=0, column=0, sticky='ew', padx=(0, 8))
    status = tk.StringVar(value='')
    open_btn = ttk.Button(main, text='Open the editor', style='Big.TButton', state='disabled',
                          command=lambda: open_editor_window(url, a.browser, a.no_open))

    def use_game(path):
        g = find_game_root(path)
        if not g:
            messagebox.showerror(APP_NAME, 'That folder does not look like an extracted Coraline disc.\n\n'
                                           'Pick the folder Dolphin\'s "Extract Entire Disc" made (or its files folder).', parent=root)
            return False
        backend.set_game(g)
        game_var.set(g)
        s = load_settings(); s['game'] = g; save_settings(s)
        open_btn.configure(state='normal')
        status.set(f'Editor running at {url}')
        return True

    def choose():
        p = filedialog.askdirectory(title='Pick the extracted Coraline disc', parent=root)
        if p and use_game(p):
            open_editor_window(url, a.browser, a.no_open)
    ttk.Button(gf, text='Change...', command=choose).grid(row=0, column=1)
    open_btn.grid(row=3, column=0, sticky='w', pady=(14, 6))
    ttk.Label(main, textvariable=status, style='Dim.TLabel').grid(row=4, column=0, sticky='w')
    ttk.Label(main, text='Keep this window open while you edit; closing it stops the editor.',
              style='Dim.TLabel').grid(row=5, column=0, sticky='w', pady=(6, 0))
    root.resizable(True, False)

    first = a.game or load_settings().get('game')
    if first and find_game_root(first):
        use_game(first)
        open_editor_window(url, a.browser, a.no_open)
    else:
        root.after(300, choose)
    root.mainloop()
    srv.shutdown()
    return 0


def main():
    for s in ('stdout', 'stderr'):
        if getattr(sys, s) is None:
            setattr(sys, s, open(os.devnull, 'w'))
    ap = argparse.ArgumentParser(description=APP_NAME)
    ap.add_argument('game', nargs='?')
    ap.add_argument('--port', type=int, default=8790)
    ap.add_argument('--browser', action='store_true')
    ap.add_argument('--no-open', action='store_true', help='do not open the editor page (testing)')
    a = ap.parse_args()
    try:
        sys.exit(run(a))
    except Exception:
        log(traceback.format_exc())
        raise


if __name__ == '__main__':
    main()
