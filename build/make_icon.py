"""Draws the app icon (a plain four-hole sewing button) into viewer/icon.ico and viewer/icon-64.png."""
import os, sys
from PIL import Image, ImageDraw, ImageFilter

OUT = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), 'viewer')


def button(size):
    S = size * 4                                   # supersample, then downscale for smooth edges
    im = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    m = S * 0.04
    # soft shadow
    sh = Image.new('RGBA', (S, S), (0, 0, 0, 0))
    ImageDraw.Draw(sh).ellipse([m + S * 0.02, m + S * 0.05, S - m + S * 0.0, S - m + S * 0.03], fill=(0, 0, 0, 110))
    im.alpha_composite(sh.filter(ImageFilter.GaussianBlur(S * 0.025)))
    # rim and face
    d.ellipse([m, m, S - m, S - m], fill=(46, 52, 122, 255))
    r2 = S * 0.12
    d.ellipse([m + r2, m + r2, S - m - r2, S - m - r2], fill=(70, 80, 170, 255))
    hl = S * 0.17
    d.arc([m + hl, m + hl, S - m - hl, S - m - hl], 200, 290, fill=(140, 150, 225, 255), width=int(S * 0.025))
    # thread cross and holes
    c, o, hr = S / 2, S * 0.13, S * 0.075
    holes = [(c - o, c - o), (c + o, c - o), (c - o, c + o), (c + o, c + o)]
    thread = (226, 214, 190, 255)
    w = int(S * 0.055)
    d.line([holes[0], holes[3]], fill=thread, width=w)
    d.line([holes[1], holes[2]], fill=thread, width=w)
    for x, y in holes:
        d.ellipse([x - hr, y - hr, x + hr, y + hr], fill=(24, 26, 60, 255))
    d.line([holes[0], holes[3]], fill=thread, width=w)
    d.line([holes[1], holes[2]], fill=thread, width=w)
    return im.resize((size, size), Image.LANCZOS)


big = button(256)
big.save(os.path.join(OUT, 'icon.ico'), sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
button(64).save(os.path.join(OUT, 'icon-64.png'))
big.save(os.path.join(os.path.dirname(os.path.abspath(__file__)), 'icon-preview.png'))
print('icons written to', OUT)
