"""Small local web server for the viewer: URL-prefix mounts, HTTP Range (needed to seek audio),
correct MIME types, and optional JSON endpoints (status out, crash reports in)."""
import os, json, posixpath, urllib.parse, functools
from http.server import ThreadingHTTPServer, SimpleHTTPRequestHandler

MIME = {'.js': 'text/javascript', '.mjs': 'text/javascript', '.json': 'application/json',
        '.glb': 'model/gltf-binary', '.gltf': 'model/gltf+json', '.png': 'image/png', '.wav': 'audio/wav',
        '.avi': 'video/x-msvideo', '.html': 'text/html', '.css': 'text/css', '.md': 'text/plain; charset=utf-8',
        '.txt': 'text/plain; charset=utf-8', '.mid': 'audio/midi'}


class Handler(SimpleHTTPRequestHandler):
    """mounts: [(url prefix, directory)], longest prefix first; status: callable -> dict for /api/status;
    crash: callable(dict) for reports posted to /api/crash by the viewer page."""
    extensions_map = {**SimpleHTTPRequestHandler.extensions_map, **MIME}
    mounts = []
    status = None
    crash = None
    index = '/viewer/index.html'

    def log_message(self, fmt, *args):
        pass

    def end_headers(self):
        self.send_header('Cache-Control', 'no-cache')
        self.send_header('Accept-Ranges', 'bytes')
        super().end_headers()

    def do_GET(self):
        path = urllib.parse.urlsplit(self.path).path
        if path in ('/', ''):
            self.send_response(302); self.send_header('Location', self.index); self.end_headers(); return
        if path == '/api/status' and self.status is not None:
            body = json.dumps(self.status()).encode('utf-8')
            self.send_response(200)
            self.send_header('Content-Type', 'application/json')
            self.send_header('Content-Length', str(len(body)))
            self.end_headers(); self.wfile.write(body); return
        return super().do_GET()

    def do_POST(self):
        # only the viewer's own page may write: other websites send their own Origin
        host = self.headers.get('Host', '')
        own = host.rsplit(':', 1)[0] in ('127.0.0.1', 'localhost') and self.headers.get('Origin') == f'http://{host}'
        n = int(self.headers['Content-Length']) if (self.headers.get('Content-Length') or '').isdigit() else -1
        code = 404 if self.path != '/api/crash' or self.crash is None else 403 if not own else 413 if not 0 <= n <= 65536 else 204
        if code == 204:
            try:
                self.crash(json.loads(self.rfile.read(n)))
            except ValueError:
                code = 400
        else:
            self.close_connection = True                       # the body was not read
        self.send_response(code); self.send_header('Content-Length', '0'); self.end_headers()

    def translate_path(self, path):
        path = urllib.parse.unquote(urllib.parse.urlsplit(path).path)
        path = posixpath.normpath(path)
        for prefix, root in self.mounts:
            p = prefix.rstrip('/')
            if path == p or path.startswith(p + '/'):
                rel = path[len(p):].replace('\\', '/').lstrip('/')     # Windows also splits on backslashes
                parts = [x for x in rel.split('/') if x not in ('', '.', '..')]
                if any(':' in x for x in parts):                       # drive letters, alternate streams
                    break
                full = os.path.join(root, *parts)
                if os.path.commonpath([os.path.abspath(root), os.path.abspath(full)]) != os.path.abspath(root):
                    break
                return full
        return os.path.join(os.devnull, 'missing')            # nothing outside the mounts is served

    def send_head(self):
        rng = self.headers.get('Range')
        path = self.translate_path(self.path)
        if not rng or not rng.startswith('bytes=') or not os.path.isfile(path):
            return super().send_head()
        size = os.path.getsize(path)
        a, _, b = rng[6:].split(',')[0].strip().partition('-')
        try:
            start, end = (max(0, size - int(b)), size - 1) if a == '' else (int(a), int(b) if b else size - 1)
        except ValueError:
            return super().send_head()
        end = min(end, size - 1)
        if start >= size or start > end:
            self.send_error(416); return None
        f = open(path, 'rb'); f.seek(start)
        self.send_response(206)
        self.send_header('Content-Type', self.guess_type(path))
        self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.send_header('Content-Length', str(end - start + 1))
        self.end_headers()
        self._range_left = end - start + 1
        return f

    def copyfile(self, source, outputfile):
        left = getattr(self, '_range_left', None)
        if left is None:
            return super().copyfile(source, outputfile)
        self._range_left = None
        try:
            while left > 0:
                buf = source.read(min(65536, left))
                if not buf: break
                outputfile.write(buf); left -= len(buf)
        except (ConnectionResetError, BrokenPipeError):
            pass


def make_server(port, mounts, status=None, host='127.0.0.1', tries=20, crash=None):
    """Starts on the first free port from `port`. Returns (server, port)."""
    mounts = sorted(mounts, key=lambda m: -len(m[0]))
    cls = type('MountedHandler', (Handler,), {'mounts': mounts, 'status': staticmethod(status) if status else None,
                                           'crash': staticmethod(crash) if crash else None})
    last = None
    for p in range(port, port + tries):
        try:
            return ThreadingHTTPServer((host, p), cls), p
        except OSError as e:
            last = e
    raise last
