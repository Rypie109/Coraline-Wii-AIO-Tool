"""Serve the project's viewer and converted/ folder (for working inside this repository).

usage: python -I serve_viewer.py [--port 8765] [--open]

To view an extracted copy of the game directly (converting it on first run), use
CoralineViewer.bat / tools/coraline_app.py instead.
"""
import os, sys, argparse, webbrowser
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from coraline.webserver import make_server

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--port', type=int, default=8765)
    ap.add_argument('--open', action='store_true', help='open the viewer in the default browser')
    a = ap.parse_args()
    srv, port = make_server(a.port, [('/viewer', os.path.join(ROOT, 'viewer')), ('/converted', os.path.join(ROOT, 'converted'))])
    url = f'http://127.0.0.1:{port}/viewer/index.html'
    print(f'Serving {ROOT}\nViewer: {url}\nCtrl+C to stop.', flush=True)
    if a.open:
        webbrowser.open(url)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == '__main__':
    main()
