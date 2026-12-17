"""Original V2 responsibility-rooms sprite kit and deterministic character compositor (rooms-kit-2).

Author: Maya (emp-0003), ART-ROOMS-001 (revision 2, after owner review of submission 499).
All artwork is original pixel art drawn procedurally by this file on an integer pixel grid
(outlines, 3-4 tone hue-shifted ramps, dithering and textures). No third-party art, fonts,
models or references are embedded. Dedicated under CC0 1.0, matching assets/workplace/README.md.
Visual target: OFFICE-DESIGN-002 (assets/workplace/redesign-v2/workplace-concept.png), a warm
brick loft studio, redrawn in a front three-quarter view so seats tile as modules.

Usage (repository root, Python 3.10+ standard library only):
  python assets/workplace/rooms/source/kit.py build
  python assets/workplace/rooms/source/kit.py compose --employee-id emp-0042 \
      --role "Customer Support Representative" --department Support --out-dir OUTDIR

'build' regenerates every PNG/SVG, parts.json, examples, the room mockup, preview HTML and
manifest.json in place. 'compose' writes <id>-seated.png/.svg and <id>-portrait.png/.svg to
OUTDIR (refuses to overwrite) and prints their SHA-256; it is the reference implementation of
generation-rules.md for SPRITE-HIRE-001. It reads no organization data and makes no network or
model calls, so a hire costs no tokens.
"""
import argparse, hashlib, json, re, struct, sys, unicodedata, zlib
from pathlib import Path

GENERATOR_VERSION = 'rooms-kit-2'
ROOT = Path(__file__).resolve().parents[1]
LICENSE = 'CC0-1.0'
SEAT = 96

# ---------------------------------------------------------------- colour helpers
def hx(s):
    s = s.lstrip('#')
    if len(s) == 6:
        s += 'ff'
    return tuple(int(s[i:i + 2], 16) for i in (0, 2, 4, 6))

def mix(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3)) + (a[3],)

SHADOW_HUE = (24, 14, 38, 255)    # shadows shift toward cool violet
LIGHT_HUE = (255, 244, 214, 255)  # highlights shift toward warm cream
INK = (36, 24, 34, 255)

def dk(c, f):
    return mix(c, SHADOW_HUE, f)

def lt(c, f):
    return mix(c, LIGHT_HUE, f)

def al(c, a):
    return c[:3] + (a,)

def to_hex(c):
    return '#%02x%02x%02x' % c[:3]

P = {k: hx(v) for k, v in {  # OFFICE-DESIGN-002 palette: warm wood, slate, deep teal, cream, sage, brick
    'wood': '#b47a4b', 'wood_light': '#d6a06b', 'wood_dark': '#7c4f31', 'wood_deep': '#5a3823',
    'brick': '#a5523a', 'mortar': '#cdb59c', 'plaster': '#eadfc8', 'cream': '#f3e9d2',
    'slate': '#3e4a55', 'slate_light': '#5d6c78', 'metal': '#2b2e34', 'steel': '#8e979e',
    'teal': '#1f5f63', 'teal_light': '#3a8a8c', 'sage': '#8faa86', 'sage_dark': '#5f7d5a',
    'leaf': '#3f7a3c', 'leaf_light': '#6aa654', 'leaf_dark': '#2a5230', 'green_deep': '#2f5d50',
    'terracotta': '#b8613f', 'amber': '#d99a2b', 'sky': '#cfe2e6', 'sky_low': '#f2e8cf',
    'screen': '#142028', 'paper': '#fbf6ea', 'charcoal': '#34363d', 'rose': '#d9837a',
}.items()}

# ---------------------------------------------------------------- canvas + masks
class Canvas:
    def __init__(self, w, h):
        self.w, self.h = w, h
        self.p = [None] * (w * h)

    def put(self, x, y, c):
        if c is None or c[3] == 0 or not (0 <= x < self.w and 0 <= y < self.h):
            return
        i = y * self.w + x
        b = self.p[i]
        if c[3] >= 255 or b is None:
            self.p[i] = c
            return
        a = c[3] / 255.0
        ba = b[3] / 255.0
        oa = a + ba * (1 - a)
        self.p[i] = tuple(int(round((c[k] * a + b[k] * ba * (1 - a)) / oa)) for k in range(3)) + (int(round(oa * 255)),)

    def get(self, x, y):
        if 0 <= x < self.w and 0 <= y < self.h:
            return self.p[y * self.w + x]
        return None

    def fill(self, m, c):
        for x, y in m:
            self.put(x, y, c)

    def blit(self, o, ox=0, oy=0):
        for y in range(o.h):
            for x in range(o.w):
                c = o.p[y * o.w + x]
                if c is not None:
                    self.put(x + ox, y + oy, c)

    def crop(self, x0, y0, w, h):
        o = Canvas(w, h)
        for y in range(h):
            for x in range(w):
                o.p[y * w + x] = self.get(x + x0, y + y0)
        return o

def R(x, y, w, h):
    return {(i, j) for i in range(x, x + w) for j in range(y, y + h)}

def RR(x, y, w, h, r):
    m = set()
    for i in range(x, x + w):
        for j in range(y, y + h):
            dx = max(x + r - (i + .5), 0, (i + .5) - (x + w - r))
            dy = max(y + r - (j + .5), 0, (j + .5) - (y + h - r))
            if dx * dx + dy * dy <= r * r + 0.01:
                m.add((i, j))
    return m

def E(cx, cy, rx, ry):
    m = set()
    for i in range(int(cx - rx) - 1, int(cx + rx) + 2):
        for j in range(int(cy - ry) - 1, int(cy + ry) + 2):
            if ((i + .5 - cx) / rx) ** 2 + ((j + .5 - cy) / ry) ** 2 <= 1.0:
                m.add((i, j))
    return m

def POLY(pts):
    xs = [p[0] for p in pts]; ys = [p[1] for p in pts]
    m = set()
    n = len(pts)
    for j in range(int(min(ys)) - 1, int(max(ys)) + 2):
        for i in range(int(min(xs)) - 1, int(max(xs)) + 2):
            px, py, inside = i + .5, j + .5, False
            for k in range(n):
                x1, y1 = pts[k]; x2, y2 = pts[(k + 1) % n]
                if (y1 > py) != (y2 > py) and px < (x2 - x1) * (py - y1) / (y2 - y1) + x1:
                    inside = not inside
            if inside:
                m.add((i, j))
    return m

def LINE(x0, y0, x1, y1, t=1):
    m = set()
    n = int(max(abs(x1 - x0), abs(y1 - y0)) * 2) + 1
    for k in range(n + 1):
        px = x0 + (x1 - x0) * k / n; py = y0 + (y1 - y0) * k / n
        m |= R(int(round(px - t / 2.0)), int(round(py - t / 2.0)), t, t)
    return m

def ROW(y, xs):
    return {(x, y) for x in xs}

def clip(m, f):
    return {p for p in m if f(*p)}

def dilate(m):
    out = set(m)
    for x, y in m:
        out.update(((x + 1, y), (x - 1, y), (x, y + 1), (x, y - 1)))
    return out

def outline_color(base):
    return mix(dk(base, 0.62), INK, 0.55)

def paint(cv, m, base, ink=True, band=0.6, hi=True, rim=True, ink_color=None, hi_f=0.3, sh_f=0.24):
    """Fill a part with a 4-tone ramp: highlight (top/left), base, shadow band (lower part) with a
    dithered transition, rim shadow (right/bottom) and a selective dark outline."""
    if not m:
        return
    if ink:
        oc = ink_color or outline_color(base)
        for x, y in dilate(m) - m:
            cv.put(x, y, oc)
    ys = [p[1] for p in m]
    y0, y1 = min(ys), max(ys)
    by = y0 + band * (y1 - y0 + 1) if band else 10 ** 9
    H, S, S2 = lt(base, hi_f), dk(base, sh_f), dk(base, sh_f + 0.16)
    for x, y in m:
        c = base
        if y >= by or (y >= by - 2 and (x + y) % 2 == 0):
            c = S
        if rim and (x + 1, y) not in m:
            c = S
        if (x, y + 1) not in m:
            c = S2
        if hi and ((x, y - 1) not in m or (x - 1, y) not in m) and (x, y + 1) in m and (x + 1, y) in m:
            c = H
        cv.put(x, y, c)

class Rng:
    def __init__(self, seed):
        self.s = int.from_bytes(hashlib.sha256(str(seed).encode('utf-8')).digest()[:8], 'big') or 1

    def next(self):
        x = self.s
        x ^= (x << 13) & 0xFFFFFFFFFFFFFFFF; x ^= x >> 7; x ^= (x << 17) & 0xFFFFFFFFFFFFFFFF
        self.s = x
        return x

    def int(self, a, b):
        return a + self.next() % (b - a + 1)

    def pick(self, seq):
        return seq[self.next() % len(seq)]

# ---------------------------------------------------------------- writers
def png_bytes(cv):
    raw = bytearray()
    for y in range(cv.h):
        raw.append(0)
        for x in range(cv.w):
            c = cv.p[y * cv.w + x] or (0, 0, 0, 0)
            raw.extend(c)
    def chunk(t, data):
        return struct.pack('>I', len(data)) + t + data + struct.pack('>I', zlib.crc32(t + data) & 0xffffffff)
    return (b'\x89PNG\r\n\x1a\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', cv.w, cv.h, 8, 6, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(bytes(raw), 9)) + chunk(b'IEND', b''))

def svg_text(cv, label, comment):
    out = ['<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" width="%d" height="%d" role="img" aria-label="%s" shape-rendering="crispEdges">' % (cv.w, cv.h, cv.w, cv.h, label),
           '<!-- %s -->' % comment.replace('--', '-')]
    for y in range(cv.h):
        x = 0
        while x < cv.w:
            c = cv.p[y * cv.w + x]
            if c is None:
                x += 1; continue
            x2 = x
            while x2 + 1 < cv.w and cv.p[y * cv.w + x2 + 1] == c:
                x2 += 1
            op = '' if c[3] == 255 else ' fill-opacity="%.3f"' % (c[3] / 255.0)
            out.append('<rect x="%d" y="%d" width="%d" height="1" fill="%s"%s/>' % (x, y, x2 - x + 1, to_hex(c), op))
            x = x2 + 1
    out.append('</svg>')
    return '\n'.join(out) + '\n'

def lum(c):
    return 0.299 * c[0] + 0.587 * c[1] + 0.114 * c[2]

# ---------------------------------------------------------------- character parts
SKIN = ['#f6dcc6', '#eec3a0', '#dca57c', '#c68a5f', '#a86e47', '#8a5434', '#6c3f27', '#4e2c1c']
HAIR_COLORS = ['#2a1d18', '#3d2a20', '#5c3a24', '#7d4a28', '#a0522d', '#c9853f', '#e0bf74', '#8c8f97',
               '#d9d4cc', '#1f2a33', '#2f6f73', '#b9576f']
TOP_COLORS = ['#1f5f63', '#6f8f6c', '#b8613f', '#c99a3a', '#34466b', '#6b4a6b', '#4b5a66', '#e7dcc2',
              '#2f5d50', '#9a4a32', '#5a7fa0', '#3a3b44']
BOTTOM_COLORS = ['#2d3440', '#4a3b2f', '#3b4a5e', '#5b5b4f', '#6b5440', '#262a30']
SHOE_COLORS = ['#26262b', '#5a3b2a', '#e8e2d6', '#7a2f2a']
IRIS = ['#5a3a22', '#3d6b8a', '#4f7a45', '#6b5a3a', '#2a2a2a']

def mirror(m):
    return {(95 - x, y) for x, y in m}

def sym(m):
    return m | mirror(m)

def cap(bottom, top=6, rx=11.5, ry=8.5):
    return clip(E(48, top + ry, rx, ry), lambda x, y: y <= bottom)

def hair_masks(style):
    """Return (back, front) masks for a hair style on the seat grid (head box x38-57, y9-28)."""
    back, front = set(), set()
    if style == 'short':
        front = cap(15) | R(37, 12, 3, 7) | R(56, 12, 3, 6) | ROW(16, range(39, 47)) | ROW(17, range(39, 43)) | ROW(16, range(52, 57))
    elif style == 'buzz':
        front = cap(13, top=8, rx=10.5, ry=6.5) | R(38, 12, 2, 4) | R(56, 12, 2, 4)
    elif style == 'bob':
        front = clip(E(48, 16, 12.5, 9.5), lambda x, y: y <= 16) | RR(35, 12, 5, 17, 2) | RR(56, 12, 5, 17, 2) | (R(39, 16, 18, 2) - {(44, 17), (50, 17), (45, 17)})
    elif style == 'long':
        back = RR(34, 12, 28, 31, 7)
        front = cap(15) | R(36, 12, 4, 22) | R(56, 12, 4, 22) | ROW(16, range(46, 57)) | ROW(17, range(50, 57)) | ROW(18, range(53, 57))
    elif style == 'bun':
        front = cap(15, top=7) | E(48, 6, 5.5, 4.5) | R(37, 13, 2, 5) | R(57, 13, 2, 5) | ROW(16, range(40, 45))
    elif style == 'ponytail':
        back = LINE(58, 13, 63, 31, 5) | E(60, 13, 4, 4)
        front = cap(15, top=7) | R(37, 12, 2, 6) | R(57, 12, 2, 5) | ROW(16, range(48, 57)) | ROW(17, range(52, 57))
    elif style == 'curly':
        blobs = [(40, 13), (44, 10), (48, 9), (52, 10), (56, 13), (38, 18), (58, 18), (43, 14), (53, 14), (48, 13)]
        front = set()
        for cx, cy in blobs:
            front |= E(cx, cy, 4.6, 4.6)
        front = clip(front, lambda x, y: y <= 17 or x <= 39 or x >= 56)
        back = E(37.5, 23, 3.8, 4.5) | E(58.5, 23, 3.8, 4.5)
    elif style == 'afro':
        big = E(48, 15, 16, 13.5)
        back = big
        front = clip(big, lambda x, y: (y <= 14 or x < 39 or x >= 57) and y <= 24)
    elif style == 'sidepart':
        front = cap(15) | POLY([(37, 12), (50, 9), (58, 13), (58, 19), (53, 15.5), (44, 17.5), (37, 20)]) | R(56, 12, 3, 7)
    elif style == 'spiky':
        front = cap(15, top=7) | POLY([(37, 16), (37, 9), (40, 11), (42, 4.5), (46, 9), (49, 3.5), (52, 8.5), (57, 5), (56, 11), (60, 10), (59, 17)]) | ROW(16, range(40, 47)) | {(41, 17), (42, 17)}
    elif style == 'puffs':
        back = E(37.5, 10, 6, 6) | E(58.5, 10, 6, 6)
        front = cap(14, top=8) | R(38, 12, 2, 4) | R(56, 12, 2, 4)
    return back, front

HAIR_STYLES = ['afro', 'bob', 'bun', 'buzz', 'curly', 'long', 'ponytail', 'puffs', 'short', 'sidepart', 'spiky']
TOP_STYLES = ['blazer', 'cardigan', 'collared', 'hoodie', 'sweater', 'tee', 'turtleneck']
EYES = ['round', 'happy', 'wide', 'sleepy']
BROWS = ['flat', 'arched', 'soft']
MOUTHS = ['smile', 'grin', 'small', 'smirk']
FACIAL = ['none', 'none', 'none', 'none', 'none', 'beard', 'stubble', 'mustache', 'goatee']
GLASSES = ['square', 'round']
GLASS_COLORS = ['#22252b', '#6b3f22', '#c8a24a']

CUES = {  # role cues; each occupies one slot so two cues never collide
    'headset': 'ears', 'headphones': 'ears', 'glasses': 'face', 'tie': 'torso', 'badge': 'torso',
    'stylus': 'right-hand', 'magnifier': 'right-hand', 'clipboard': 'left-arm', 'notebook': 'left-arm', 'sketchbook': 'left-arm',
}

def shine(cv, m, base, kind='arc'):
    if not m:
        return
    y0 = min(p[1] for p in m)
    L = lt(base, 0.42); L2 = lt(base, 0.22)
    for x, y in m:
        if (x, y - 1) not in m or (x, y + 1) not in m or (x - 1, y) not in m or (x + 1, y) not in m:
            continue
        if kind == 'arc':
            d = ((x - 45.5) / 6.0) ** 2 + ((y - (y0 + 5)) / 2.6) ** 2
            if 0.55 <= d <= 1.0 and y <= y0 + 5:
                cv.put(x, y, L)
            elif 0.3 <= d < 0.55 and y <= y0 + 4 and (x + y) % 2 == 0:
                cv.put(x, y, L2)
        elif kind == 'curl':
            if (x * 3 + y * 5) % 7 == 0:
                cv.put(x, y, L)
            elif (x * 5 + y * 3) % 11 == 0:
                cv.put(x, y, dk(base, 0.25))
        elif kind == 'fuzz':
            if (x + 2 * y) % 5 == 0 and (x * y) % 3 != 0:
                cv.put(x, y, L2)

def draw_face(cv, c, skin):
    f = c['face']
    eye = hx('#2b1f2a') if lum(skin) > 120 else hx('#140c12'); iris = hx(f['iris']); white = hx('#fbf8f2')
    def eye_at(x, w):
        if f['eyes'] == 'happy':
            for (ex, ey) in ((x, 20), (x + 1, 19), (x + 2, 20)):
                cv.put(ex, ey, eye)
        elif f['eyes'] == 'sleepy':
            for i in range(3):
                cv.put(x + i, 19, dk(skin, 0.25)); cv.put(x + i, 20, eye)
            cv.put(x + 1, 21, iris)
        else:
            ww = 3 if f['eyes'] == 'wide' else 2
            xx = x if ww == 3 else x + (1 if x < 48 else 0)
            for i in range(ww):
                for j in range(3):
                    cv.put(xx + i, 19 + j, eye)
            cv.put(xx + ww - 1, 21, iris)
            cv.put(xx, 19, white)
            if lum(skin) < 110:  # eye whites keep dark-skinned faces readable
                cv.put(xx - 1 if x < 48 else xx + ww, 20, hx('#efe6d8'))
    eye_at(41, 3); eye_at(52, 3)
    nose = dk(skin, 0.2)
    cv.put(47, 23, nose); cv.put(48, 23, lt(skin, 0.15))
    lip = hx('#8a3b3b')
    mo = f['mouth']
    if mo == 'smile':
        for p in ((45, 25), (46, 26), (47, 26), (48, 26), (49, 26), (50, 25)):
            cv.put(p[0], p[1], lip)
    elif mo == 'grin':
        cv.fill(R(46, 25, 4, 2), lip); cv.fill(ROW(25, range(46, 50)), white); cv.put(45, 25, lip); cv.put(50, 25, lip)
    elif mo == 'small':
        cv.fill(ROW(26, range(47, 49)), lip)
    else:
        for p in ((46, 26), (47, 26), (48, 26), (49, 25)):
            cv.put(p[0], p[1], lip)
    if f['blush']:
        pink = (232, 118, 118, 120)
        cv.fill(ROW(23, (41, 42)) | ROW(23, (53, 54)), pink)
    if f['freckles']:
        fr = dk(skin, 0.3)
        for p in ((42, 22), (44, 23), (51, 23), (53, 22)):
            cv.put(p[0], p[1], fr)

def draw_brows(cv, c, hair):
    col = dk(hair, 0.25)
    b = c['face']['brows']
    if b == 'flat':
        m = ROW(17, range(41, 44))
    elif b == 'arched':
        m = {(41, 18), (42, 17), (43, 17)}
    else:
        m = ROW(17, (42, 43))
    cv.fill(sym(m), col)

def draw_facial(cv, c, skin, hair):
    fh = c['facial']
    if hair in (hx('#2f6f73'), hx('#b9576f')) or lum(hair) > 170:
        hair = hx('#5c3a24') if lum(skin) > 120 else hx('#2a1d18')
    if fh == 'beard':
        m = clip(RR(37, 17, 22, 15, 7) - RR(40, 11, 16, 16, 6), lambda x, y: y >= 22) | R(45, 24, 6, 1)
        m -= R(46, 25, 4, 2)
        paint(cv, m, hair, band=0.6, hi_f=0.18)
        cv.fill(R(46, 25, 4, 1), hx('#8a3b3b'))
    elif fh == 'mustache':
        cv.fill(R(45, 24, 6, 1) | {(44, 25), (51, 25)}, dk(hair, 0.1))
    elif fh == 'goatee':
        paint(cv, RR(46, 26, 4, 4, 1), dk(hair, 0.05), band=0, hi_f=0.15)
        cv.fill(R(45, 24, 6, 1), dk(hair, 0.1))
    elif fh == 'stubble':
        col = al(mix(skin, hair, 0.45), 200)
        for x, y in clip(RR(38, 20, 20, 9, 5) - RR(41, 12, 14, 12, 4), lambda x, y: y >= 22):
            if (x + y) % 2 == 0 and not (46 <= x <= 49 and 25 <= y <= 26):
                cv.put(x, y, col)

def draw_glasses(cv, style, color):
    col = hx(color)
    lens = (235, 246, 250, 45)
    for x0 in (40, 51):
        box = R(x0, 18, 5, 4)
        inner = R(x0 + 1, 19, 3, 2)
        frame = box - inner
        if style == 'round':
            frame -= {(x0, 18), (x0 + 4, 18), (x0, 21), (x0 + 4, 21)}
        cv.fill(inner, lens)
        cv.fill(frame, col)
        cv.put(x0 + 1, 19, (255, 255, 255, 200))
    cv.fill(ROW(19, range(45, 51)) - {(46, 19), (47, 19), (48, 19), (49, 19)}, col)
    cv.fill(ROW(18, range(46, 50)), col)
    cv.fill(ROW(19, (38, 39, 56, 57)), col)

def draw_arms(cv, sleeve, skin, mode):
    """mode: 'long' sleeves to the wrist, 'short' sleeves to y39, 'rolled' to y41 with a cuff roll."""
    up = LINE(36.5, 35, 36.5, 43, 5); fore = LINE(36.5, 43, 41.5, 47.5, 4)
    arm = up | fore
    arm = arm | mirror(arm)
    if mode == 'long':
        paint(cv, arm, sleeve, band=0.62)
        cuff = clip(arm, lambda x, y: y >= 46)
        cv.fill(cuff, dk(sleeve, 0.3))
    else:
        cut = 39 if mode == 'short' else 41
        paint(cv, clip(arm, lambda x, y: y > cut), skin, band=0.7)
        sl = clip(arm, lambda x, y: y <= cut)
        paint(cv, sl, sleeve, band=0.6)
        if mode == 'rolled':
            cv.fill(clip(sl, lambda x, y: y >= cut - 1), lt(sleeve, 0.25))
    hands = E(42, 49, 3, 2.4) | E(54, 49, 3, 2.4)
    paint(cv, hands, skin, band=0, hi_f=0.2)
    knuckle = dk(skin, 0.28)
    for x in (41, 43, 52, 54):
        cv.put(x, 50, knuckle)

def draw_top(cv, c, top, acc, skin):
    st = c['top']
    torso = RR(36, 31, 24, 14, 5) | R(36, 38, 24, 12)
    if st == 'hoodie':
        paint(cv, RR(38, 27, 20, 7, 3), dk(top, 0.18), band=0)
    if st == 'turtleneck':
        pass
    paint(cv, torso, top, band=0.72)
    line = dk(top, 0.32)
    if st == 'tee':
        cv.fill(ROW(31, range(44, 52)) | {(43, 32), (52, 32)}, line)
        paint(cv, RR(45, 36, 6, 4, 1), acc, ink=False, band=0)
        cv.put(46, 37, lt(acc, 0.5))
        draw_arms(cv, top, skin, 'short')
    elif st == 'hoodie':
        cv.fill(R(45, 32, 1, 6) | R(50, 32, 1, 6), hx('#efe6d4'))
        cv.fill(ROW(44, range(41, 55)) | R(41, 45, 1, 4) | R(54, 45, 1, 4), line)
        cv.fill(ROW(48, range(37, 59)), dk(top, 0.2))
        draw_arms(cv, top, skin, 'long')
    elif st == 'cardigan':
        inner = lt(acc, 0.35)
        paint(cv, R(44, 31, 8, 19), inner, ink=False, band=0.7)
        cv.fill(R(43, 31, 1, 19) | R(52, 31, 1, 19), line)
        for y in (36, 40, 44):
            cv.put(42, y, hx('#efe6d4'))
        for x in range(37, 43):
            if x % 2 == 0:
                cv.put(x, 47, dk(top, 0.15))
        draw_arms(cv, top, skin, 'long')
    elif st == 'blazer':
        shirt = hx('#eef0ea')
        cv.fill(POLY([(43.5, 31), (52.5, 31), (48, 41)]), shirt)
        lap = dk(top, 0.22)
        cv.fill(POLY([(42.5, 31), (45.5, 31), (48.2, 41), (44.5, 38)]), lap)
        cv.fill(mirror(POLY([(42.5, 31), (45.5, 31), (48.2, 41), (44.5, 38)])), lap)
        cv.fill({(55, 37), (56, 37), (55, 38)}, acc)
        cv.put(47, 44, line); cv.put(47, 47, line)
        draw_arms(cv, top, skin, 'long')
        cv.fill(ROW(46, (40, 41, 54, 55)), shirt)
    elif st == 'sweater':
        for x in range(37, 59):
            cv.put(x, 37 + (x // 2) % 2, acc)
            cv.put(x, 40 - (x // 2) % 2, acc)
            if x % 2 == 0:
                cv.put(x, 42, lt(acc, 0.3))
        cv.fill(ROW(31, range(43, 53)), line)
        for x in range(37, 59, 2):
            cv.put(x, 48, dk(top, 0.3))
        draw_arms(cv, top, skin, 'long')
    elif st == 'collared':
        col = lt(top, 0.45)
        cv.fill(POLY([(42.5, 30), (47.5, 31), (45, 34.5)]) | mirror(POLY([(42.5, 30), (47.5, 31), (45, 34.5)])), col)
        cv.fill(R(47, 33, 2, 17), dk(top, 0.12))
        for y in (36, 40, 44):
            cv.put(47, y, hx('#efe6d4'))
        draw_arms(cv, top, skin, 'rolled')
    elif st == 'turtleneck':
        fold = RR(42, 26, 12, 6, 2)
        paint(cv, fold, top, band=0)
        for x in range(43, 53, 2):
            cv.fill(R(x, 27, 1, 4), dk(top, 0.2))
        draw_arms(cv, top, skin, 'long')

def draw_cue_under(cv, cue):
    if cue == 'clipboard':
        paint(cv, R(29, 37, 7, 11), hx('#8a5a36'), band=0)
        cv.fill(R(30, 39, 5, 8), P['paper'])
        for y in (41, 43, 45):
            cv.fill(ROW(y, range(31, 34)), P['slate_light'])
        cv.fill(R(31, 36, 3, 2), P['steel'])
    elif cue in ('notebook', 'sketchbook'):
        cover = P['teal'] if cue == 'notebook' else P['terracotta']
        paint(cv, R(29, 38, 7, 10), cover, band=0.6)
        cv.fill(R(35, 39, 1, 8), P['paper'])
        if cue == 'sketchbook':
            cv.fill({(31, 41), (32, 41), (31, 42), (33, 43)}, P['sage'])
        else:
            cv.fill(R(30, 40, 1, 7), dk(cover, 0.3))

def draw_cue_torso(cv, cue, acc):
    if cue == 'tie':
        tie = hx('#9a3b2e') if acc[0] < 120 else acc
        paint(cv, R(47, 32, 2, 2), tie, band=0, ink=False)
        paint(cv, POLY([(46.5, 34), (49.5, 34), (50, 44), (48, 46.5), (46, 44)]), tie, band=0.6, ink_color=dk(tie, 0.55))
    elif cue == 'badge':
        strap = P['teal_light']
        cv.fill(LINE(42.5, 31, 46.5, 40, 1) | LINE(53.5, 31, 49.5, 40, 1), strap)
        paint(cv, RR(45, 40, 6, 7, 1), P['paper'], band=0)
        cv.fill(R(46, 41, 2, 2), P['teal']); cv.fill(ROW(44, range(46, 50)), P['slate_light']); cv.fill(ROW(45, range(46, 49)), P['amber'])

def draw_cue_head(cv, cue, acc):
    if cue == 'headphones':
        band = clip(E(48, 19, 13.5, 12.5) - E(48, 19, 11.5, 10.5), lambda x, y: y <= 14)
        paint(cv, band, P['metal'], band=0, hi_f=0.35)
        for x0 in (33, 58):
            paint(cv, RR(x0, 15, 5, 10, 2), P['metal'], band=0.6, hi_f=0.3)
            cv.fill(R(x0 + 1, 17, 3, 6), acc if acc[0] + acc[1] > 160 else P['terracotta'])
    elif cue == 'headset':
        band = clip(E(48, 19, 12.5, 11.5) - E(48, 19, 11.5, 10.5), lambda x, y: y <= 14)
        cv.fill(band, P['metal'])
        paint(cv, RR(34, 17, 4, 6, 1), P['metal'], band=0)
        paint(cv, RR(58, 17, 4, 6, 1), P['metal'], band=0)
        cv.fill(LINE(36.5, 23, 43.5, 26, 1), P['metal'])
        cv.fill(R(43, 25, 2, 2), P['teal_light'])

def draw_cue_hand(cv, cue):
    if cue == 'stylus':
        cv.fill(LINE(55.5, 50, 60.5, 41, 1), P['amber'])
        cv.fill(LINE(56.5, 50, 61.5, 41, 1), dk(P['amber'], 0.3))
        cv.put(61, 40, P['rose']); cv.put(62, 40, P['rose']); cv.put(55, 51, INK)
    elif cue == 'magnifier':
        cv.fill(LINE(58.5, 45, 55.5, 49, 2), hx('#6b4a2f'))
        ring = E(61, 41.5, 4, 4) - E(61, 41.5, 2.6, 2.6)
        cv.fill(E(61, 41.5, 2.6, 2.6), (200, 232, 236, 150))
        cv.fill(ring, P['metal'])
        cv.put(60, 40, (255, 255, 255, 220))

def draw_character(c):
    cv = Canvas(SEAT, SEAT)
    neutral = c.get('neutral', False)
    skin, hair, top, acc = hx(c['skin']), hx(c['hair_color']), hx(c['top_color']), hx(c['accent'])
    bot, shoe = hx(c['bottom_color']), hx(c['shoes'])
    back, front = hair_masks(c['hair']) if not neutral else (set(), set())
    if back:
        paint(cv, back, dk(hair, 0.1), band=0.5, hi_f=0.18)
        if c['hair'] in ('afro', 'curly', 'puffs'):
            shine(cv, back, dk(hair, 0.1), 'curl' if c['hair'] != 'afro' else 'fuzz')
    cues = c.get('cues', [])
    for cue in cues:
        if CUES[cue] == 'left-arm':
            draw_cue_under(cv, cue)
    under = dk(bot, 0.22)  # shins sit in the shade under the desk
    for x in (41, 50):
        paint(cv, R(x, 64, 5, 20), under, band=0.6)
        cv.fill(R(x + 1, 67, 1, 12), lt(under, 0.1))
        cv.fill(ROW(64, range(x, x + 5)), dk(under, 0.3))
    for x in (39, 49):
        paint(cv, RR(x, 83, 8, 5, 2), shoe, band=0.55, hi_f=0.35)
        cv.fill(ROW(87, range(x + 1, x + 7)), mix(shoe, P['cream'], 0.55))
    paint(cv, R(44, 27, 8, 5), dk(skin, 0.18), band=0, hi=False)
    draw_top(cv, c, top, acc, skin)
    for cue in cues:
        if CUES[cue] == 'torso':
            draw_cue_torso(cv, cue, acc)
    paint(cv, E(37.5, 20.5, 2, 3) | E(58.5, 20.5, 2, 3), skin, band=0, hi=False)
    paint(cv, RR(38, 9, 20, 20, 7), skin, band=0.8, hi_f=0.18, sh_f=0.16)
    if neutral:
        return cv
    draw_face(cv, c, skin)
    draw_facial(cv, c, skin, hair)
    paint(cv, front, hair, band=0.62, hi_f=0.2)
    shine(cv, front, hair, {'curly': 'curl', 'afro': 'fuzz', 'buzz': 'fuzz'}.get(c['hair'], 'arc'))
    draw_brows(cv, c, hair)
    if c.get('glasses'):
        draw_glasses(cv, c['glasses'], c['glasses_color'])
        draw_face(cv, c, skin)
    for cue in cues:
        if CUES[cue] == 'ears':
            draw_cue_head(cv, cue, acc)
    for cue in cues:
        if CUES[cue] == 'right-hand':
            draw_cue_hand(cv, cue)
    return cv

# ---------------------------------------------------------------- workstation
def wood_grain(cv, m, base, seed, horizontal=True):
    rng = Rng(seed)
    G, G2 = dk(base, 0.16), lt(base, 0.14)
    rows = sorted({y for _, y in m})
    for y in rows:
        xs = sorted(x for x, yy in m if yy == y)
        if not xs:
            continue
        x = xs[0] + rng.int(0, 6)
        while x < xs[-1]:
            ln = rng.int(3, 11)
            col = G if rng.int(0, 2) else G2
            for i in range(ln):
                if (x + i, y) in m and rng.int(0, 9) > 0:
                    cv.put(x + i, y, col)
            x += ln + rng.int(5, 14)

def floor_shadow(cv, cx, cy, rx, ry):
    for x, y in E(cx, cy, rx, ry):
        cv.put(x, y, (40, 22, 30, 60))
    for x, y in E(cx, cy, rx - 6, ry - 1.5):
        cv.put(x, y, (40, 22, 30, 40))

def chair(cv, tucked=False):
    seat = P['charcoal']
    floor_shadow(cv, 48, 90, 40, 5.5)
    cv.fill(R(14, 72, 68, 2), dk(P['metal'], 0.1))  # desk back rail (behind legs and shins)
    paint(cv, R(46, 62, 4, 22), P['steel'], band=0, hi_f=0.35)
    paint(cv, LINE(35, 86.5, 61, 86.5, 3), P['metal'], band=0)
    for cx in (34, 48, 62):
        paint(cv, E(cx, 89.5, 2.6, 2), hx('#1d1f24'), band=0, hi_f=0.25)
    if tucked:
        back = RR(34, 30, 28, 22, 9)
    else:
        back = RR(31, 12, 34, 40, 9)
        for x0 in (26, 66):
            paint(cv, R(x0 + 1, 45, 2, 6), P['metal'], band=0)
            paint(cv, RR(x0, 42, 4, 3, 1), seat, band=0, hi_f=0.35)
    paint(cv, back, seat, band=0.7, hi_f=0.28)
    mesh = lt(seat, 0.1)
    inner = {p for p in back if all(q in back for q in ((p[0] + 2, p[1]), (p[0] - 2, p[1]), (p[0], p[1] + 2), (p[0], p[1] - 2)))}
    for x, y in inner:
        if (x + y) % 2 == 0:
            cv.put(x, y, mesh)
    ys = [p[1] for p in back]
    lum = min(ys) + int((max(ys) - min(ys)) * 0.68)
    cv.fill(clip(inner, lambda x, y: y == lum), dk(seat, 0.3))

def desk(cv):
    top = R(6, 50, 84, 9)
    paint(cv, top, P['wood'], band=0, rim=False, hi_f=0.22)
    wood_grain(cv, clip(top, lambda x, y: 51 <= y <= 57 and 7 <= x <= 88), P['wood'], 'desk-top')
    cv.fill(ROW(50, range(7, 89)), P['wood_light'])
    edge = R(6, 59, 84, 4)
    paint(cv, edge, P['wood_dark'], band=0.5, rim=False, hi_f=0.12)
    wood_grain(cv, clip(edge, lambda x, y: y in (60, 61)), P['wood_dark'], 'desk-edge')
    for x0 in (10, 82):
        paint(cv, R(x0, 63, 4, 26), P['metal'], band=0, hi_f=0.35)
        paint(cv, R(x0 - 2, 88, 8, 2), P['metal'], band=0, hi_f=0.3)
    cv.fill(ROW(63, range(7, 89)), (30, 18, 24, 110))

def monitor(cv, on=True):
    rng = Rng('monitor-ui')
    paint(cv, E(77.5, 53.5, 6, 1.8), P['metal'], band=0)
    paint(cv, R(76, 43, 3, 10), P['metal'], band=0, hi_f=0.3)
    body = POLY([(62.5, 23.5), (91, 19.5), (91, 47), (62.5, 44)])
    paint(cv, body, hx('#1b1d22'), band=0, hi_f=0.25, ink_color=INK)
    cv.fill(clip(body, lambda x, y: x >= 89), hx('#30333b'))
    scr = POLY([(64.5, 25.5), (88.5, 22.5), (88.5, 43.5), (64.5, 41.5)])
    if on:
        bgc = P['screen']
        for x, y in scr:
            cv.put(x, y, mix(bgc, P['teal'], 0.18 if (x + y) % 2 else 0.1))
        cv.fill(clip(scr, lambda x, y: y <= min(yy for xx, yy in scr if xx == x) + 1), hx('#2c4a55'))
        cols = [P['teal_light'], P['sage'], P['amber'], P['cream'], hx('#c9705a')]
        for y in range(28, 42, 2):
            x = 66 + rng.int(0, 3) * 2
            while x < 87:
                ln = rng.int(2, 7)
                c = rng.pick(cols)
                for i in range(ln):
                    if (x + i, y) in scr:
                        cv.put(x + i, y, c)
                x += ln + rng.int(1, 3)
        for k in range(5):
            x0, y0 = 81 + k, 30 - k
            for x, y in clip(scr, lambda x, y: x - x0 == -(y - y0) or x - x0 == -(y - y0) + 1):
                if y > 24:
                    cv.put(x, y, (255, 255, 255, 26))
        cv.fill(R(66, 50, 22, 2), (120, 220, 210, 40))  # screen glow on desk
    else:
        for x, y in scr:
            cv.put(x, y, mix(hx('#1e262d'), hx('#2a333b'), 0.5 if (x * 3 + y) % 7 == 0 else 0))
        for x, y in clip(scr, lambda x, y: 6 <= (x - 64) - (y - 24) * 0.9 <= 9):
            cv.put(x, y, (255, 255, 255, 30))
        cv.put(87, 44, hx('#c98a1b'))
    cv.fill(R(62, 29, 3, 3), hx('#f2d36b')); cv.put(62, 29, lt(hx('#f2d36b'), 0.4))
    cv.fill(R(62, 33, 3, 3), hx('#e99a9a'))

def keyboard(cv):
    kb = RR(35, 51, 26, 5, 1)
    paint(cv, kb, hx('#2c2f36'), band=0, hi_f=0.2)
    cap_c = hx('#b9bec4')
    for y in (52, 53):
        for x in range(36, 60, 2):
            cv.put(x, y, cap_c if y == 52 else dk(cap_c, 0.18))
    cv.fill(ROW(54, range(42, 54)), dk(cap_c, 0.1))
    cv.put(36, 52, P['amber']); cv.put(58, 53, P['teal_light'])
    paint(cv, R(62, 52, 9, 4), P['teal'], band=0, ink=False)
    paint(cv, E(66, 53.5, 2, 1.6), hx('#e6e1d6'), band=0, hi_f=0.2)

def lamp(cv, on=True):
    green = P['green_deep']
    if on:
        for x, y in E(25, 55, 9, 2.6):
            cv.put(x, y, (255, 232, 170, 70))
    paint(cv, E(15, 54, 4.5, 1.6), green, band=0)
    cv.fill(LINE(15, 53, 13, 40, 1) | LINE(13, 40, 20, 33, 1), P['steel'])
    cv.put(13, 40, P['metal'])
    shade = POLY([(17.5, 30.5), (27, 33), (25.5, 38.5), (16.5, 35.5)])
    paint(cv, shade, green, band=0.5, hi_f=0.3)
    cv.fill({(24, 37), (25, 37), (23, 37)}, hx('#ffe9a8') if on else hx('#6b6a5a'))

def mug(cv, steam=True):
    body = R(24, 45, 6, 7)
    paint(cv, body, P['cream'], band=0.6, hi_f=0.25)
    cv.fill(R(31, 47, 1, 3) | {(30, 46), (30, 50)}, outline_color(P['cream']))
    cv.fill(ROW(45, range(25, 29)), hx('#5a3823'))
    cv.fill(ROW(48, range(24, 30)), P['teal'])
    if steam:
        for (x, y) in ((26, 43), (27, 42), (26, 41), (27, 40), (28, 43), (29, 42), (28, 41)):
            cv.put(x, y, (255, 255, 255, 120))

def workstation(occupied=True):
    back = Canvas(SEAT, SEAT)
    chair(back, tucked=not occupied)
    front = Canvas(SEAT, SEAT)
    desk(front)
    lamp(front, on=occupied)
    mug(front, steam=occupied)
    keyboard(front)
    monitor(front, on=occupied)
    paint(front, R(29, 54, 4, 3), hx('#f2d36b'), ink=False, band=0)
    if not occupied:
        paint(front, R(40, 52, 12, 4), P['sage_dark'], band=0.5)
        cv = Canvas(SEAT, SEAT); cv.blit(back); cv.blit(front)
        return cv
    return back, front

# ---------------------------------------------------------------- room environment
BRICKS = ['#a5523a', '#9a4834', '#b0603f', '#8e4330', '#b86a48', '#a85a3c']

def bricks(cv, x0, y0, w, h, seed):
    rng = Rng(seed)
    cv.fill(R(x0, y0, w, h), P['mortar'])
    for row in range((h + 5) // 6):
        off = 8 if row % 2 else 0
        for col in range(-1, w // 16 + 2):
            bx = x0 + col * 16 - off
            by = y0 + row * 6
            base = hx(rng.pick(BRICKS))
            if rng.int(0, 11) == 0:
                base = dk(base, 0.2)
            for x in range(bx, bx + 15):
                for y in range(by, by + 5):
                    if not (x0 <= x < x0 + w and y0 <= y < y0 + h):
                        continue
                    c = base
                    if y == by:
                        c = lt(base, 0.16)
                    elif y == by + 4:
                        c = dk(base, 0.2)
                    elif x == bx + 14:
                        c = dk(base, 0.12)
                    if rng.int(0, 17) == 0:
                        c = dk(base, 0.25) if rng.int(0, 1) else lt(base, 0.25)
                    cv.put(x, y, c)
    for y in range(y0, y0 + 10):  # ambient occlusion under the ceiling beam
        for x in range(x0, x0 + w):
            if (x + y) % 2 == 0 or y < y0 + 5:
                cv.put(x, y, (30, 16, 24, 80 - (y - y0) * 7))

def beam_and_baseboard(cv, x0, w, top_h, base_y, base_h=8):
    paint(cv, R(x0, 0, w, top_h), P['wood_deep'], ink=False, band=0.6, rim=False)
    wood_grain(cv, R(x0, 1, w, top_h - 2), P['wood_deep'], 'beam')
    cv.fill(ROW(top_h - 1, range(x0, x0 + w)), INK)
    paint(cv, R(x0, base_y, w, base_h), P['wood_dark'], ink=False, band=0.6, rim=False)
    cv.fill(ROW(base_y, range(x0, x0 + w)), P['wood_light'])
    cv.fill(ROW(base_y + base_h - 1, range(x0, x0 + w)), INK)

def floor(cv, x0, y0, w, h, seed, period=None):
    rng = Rng(seed)
    tones = [P['wood'], lt(P['wood'], 0.08), dk(P['wood'], 0.08), mix(P['wood'], P['wood_light'], 0.35), dk(P['wood'], 0.14)]
    for row in range((h + 7) // 8):
        y = y0 + row * 8
        x = x0 - (row * 23) % 48
        while x < x0 + w:
            ln = 48 if period else rng.int(34, 70)
            base = tones[(row * 3 + (x // 7)) % len(tones)] if period else rng.pick(tones)
            board = clip(R(x, y, ln, 7), lambda a, b: x0 <= a < x0 + w and y0 <= b < y0 + h)
            for a, b in board:
                cv.put(a, b, base)
            for a, b in board:
                if b == y:
                    cv.put(a, b, lt(base, 0.14))
            wood_grain(cv, clip(board, lambda a, b: y + 1 <= b <= y + 5), base, '%s-%d-%d' % (seed, row, x))
            for b in range(y, y + 7):
                if x0 <= x + ln - 1 < x0 + w and y0 <= b < y0 + h:
                    cv.put(x + ln - 1, b, dk(base, 0.35))
            x += ln
        cv.fill(clip(ROW(y + 7, range(x0, x0 + w)), lambda a, b: b < y0 + h), dk(P['wood'], 0.45))

def window(cv, x0, y0, w=88, h=92, seed='window'):
    rng = Rng(seed)
    cx = x0 + w / 2.0
    opening = R(x0 + 4, y0 + 22, w - 8, h - 26) | clip(E(cx, y0 + 23, (w - 8) / 2.0, 19), lambda x, y: y <= y0 + 23)
    frame = dilate(dilate(dilate(opening)))
    paint(cv, frame - opening, hx('#24272b'), band=0, hi_f=0.18)
    top, bottom = y0 + 4, y0 + h - 4
    sky_hi, sky_lo = P['sky'], P['sky_low']
    for x, y in opening:
        t = (y - top) / float(bottom - top)
        c = mix(sky_hi, sky_lo, min(1, t * 1.3))
        if 0.35 < t < 0.5 and (x + y) % 2 == 0:
            c = mix(sky_hi, sky_lo, 0.6)
        cv.put(x, y, c)
    # distant city skyline and trees
    ground = y0 + h - 30
    x = x0 + 4
    while x < x0 + w - 4:
        bw = rng.int(6, 13); bh = rng.int(10, 34)
        col = hx('#8fa3b3') if rng.int(0, 1) else hx('#7d92a3')
        for a in range(x, x + bw):
            for b in range(ground - bh, ground + 10):
                if (a, b) in opening:
                    cv.put(a, b, col if a != x + bw - 1 else dk(col, 0.12))
        for a in range(x + 1, x + bw - 1, 2):
            for b in range(ground - bh + 2, ground + 8, 3):
                if (a, b) in opening and rng.int(0, 2) == 0:
                    cv.put(a, b, hx('#f4e4b0'))
        x += bw + rng.int(0, 2)
    for k in range(12):
        tx = x0 + 6 + k * (w - 12) // 11 + rng.int(-2, 2)
        r = rng.int(5, 8)
        for a, b in E(tx, ground + 12, r, r - 1):
            if (a, b) in opening:
                cv.put(a, b, P['leaf'] if (a + b) % 3 else P['leaf_dark'])
        for a, b in E(tx - 1, ground + 10, r - 3, r - 4):
            if (a, b) in opening and (a + b) % 2 == 0:
                cv.put(a, b, P['leaf_light'])
    for a, b in clip(opening, lambda a, b: b >= ground + 17):
        cv.put(a, b, P['sage_dark'] if (a + b) % 2 else P['leaf_dark'])
    # mullions
    mul = hx('#24272b')
    for k in (1, 2, 3):
        mx = int(x0 + 4 + (w - 8) * k / 4.0)
        cv.fill(clip(R(mx - 1, y0, 2, h), lambda a, b: (a, b) in opening), mul)
    for yy in (y0 + 23, y0 + 23 + (h - 26) // 3, y0 + 23 + 2 * (h - 26) // 3):
        cv.fill(clip(R(x0, yy, w, 2), lambda a, b: (a, b) in opening), mul)
    for k in range(3):
        for a, b in opening:
            d = (a - x0) + (b - y0) * 0.6
            if 30 + k * 26 <= d <= 33 + k * 26:
                cv.put(a, b, (255, 255, 255, 50))
    sill = R(x0 - 3, y0 + h - 2, w + 6, 4)
    paint(cv, sill, P['plaster'], band=0.5, hi_f=0.3)

def pendant(cv, cx, cord_top, drop, glow=True):
    cv.fill(R(cx, cord_top, 1, drop), INK)
    y = cord_top + drop
    if glow:
        for a, b in E(cx + .5, y + 8, 18, 12):
            if (a + b) % 2 == 0:
                cv.put(a, b, (255, 228, 160, 34))
        for a, b in E(cx + .5, y + 6, 11, 7):
            cv.put(a, b, (255, 228, 160, 40))
    shade = clip(E(cx + .5, y + 7, 9, 7), lambda a, b: b <= y + 7) | R(cx - 9, y + 7, 19, 2)
    paint(cv, shade, P['green_deep'], band=0.6, hi_f=0.3)
    paint(cv, R(cx - 1, y, 3, 2), P['metal'], band=0)
    cv.fill(E(cx + .5, y + 9.5, 3, 1.6), hx('#fff1c2'))

def books(cv, x0, y_shelf, width, rng):
    x = x0
    cols = ['#1f5f63', '#b8613f', '#c99a3a', '#6f8f6c', '#34466b', '#e7dcc2', '#6b4a6b', '#9a4a32', '#3a8a8c']
    while x < x0 + width - 3:
        kind = rng.int(0, 9)
        if kind == 0 and x < x0 + width - 12:   # potted pothos with trailing vines
            pot = R(x + 1, y_shelf - 7, 8, 7)
            paint(cv, pot, P['terracotta'], band=0.5)
            for a, b in E(x + 5, y_shelf - 9, 6, 3.5):
                cv.put(a, b, P['leaf'] if (a + b) % 3 else P['leaf_light'])
            for k, vx in enumerate((x + 1, x + 8)):
                for b in range(y_shelf - 6, y_shelf + 8 + k * 3):
                    vv = vx + (1 if (b // 3) % 2 else 0)
                    cv.put(vv, b, P['leaf'] if b % 3 else P['leaf_light'])
            x += 11
        elif kind == 1 and x < x0 + width - 12:  # storage box
            bx = R(x, y_shelf - 9, 11, 9)
            paint(cv, bx, hx('#c8a57a'), band=0.6)
            cv.fill(R(x + 4, y_shelf - 7, 3, 1), dk(hx('#c8a57a'), 0.4))
            x += 12
        else:
            bw = rng.int(3, 5); bh = rng.int(12, 18)
            col = hx(rng.pick(cols))
            if rng.int(0, 5) == 0:   # leaning book
                m = POLY([(x, y_shelf), (x + bw, y_shelf), (x + bw + 4, y_shelf - bh + 1), (x + 4, y_shelf - bh + 1)])
                paint(cv, m, col, band=0.6, hi_f=0.25)
                x += bw + 5
                continue
            m = R(x, y_shelf - bh, bw, bh)
            paint(cv, m, col, band=0.7, hi_f=0.25, ink_color=dk(col, 0.6))
            cv.fill(ROW(y_shelf - bh + 3, range(x, x + bw)), lt(col, 0.35))
            cv.fill(ROW(y_shelf - 4, range(x, x + bw)), dk(col, 0.3))
            x += bw + 1

def bookshelf(cv, x0, y0, w=68, h=96, seed='shelf'):
    rng = Rng(seed)
    for xx in (x0, x0 + w - 3):
        paint(cv, R(xx, y0, 3, h), P['metal'], band=0, hi_f=0.3)
    levels = [y0 + 2, y0 + 26, y0 + 50, y0 + 74]
    for i, ly in enumerate(levels[1:] + [y0 + h - 4]):
        books(cv, x0 + 4, ly - 1, w - 8, rng)
    for ly in levels + [y0 + h - 4]:
        paint(cv, R(x0 - 1, ly - 1, w + 2, 3), P['wood'], band=0, hi_f=0.25)
        cv.fill(ROW(ly + 2, range(x0, x0 + w)), (30, 16, 24, 90))

def framed_art(cv, x0, y0, w=40, h=30):
    paint(cv, R(x0, y0, w, h), P['wood_dark'], band=0, hi_f=0.25)
    cv.fill(R(x0 + 3, y0 + 3, w - 6, h - 6), P['cream'])
    ix, iy, iw, ih = x0 + 6, y0 + 6, w - 12, h - 12
    for y in range(iy, iy + ih):
        for x in range(ix, ix + iw):
            t = (y - iy) / float(ih)
            cv.put(x, y, mix(hx('#f2d9a8'), hx('#e9b48a'), t))
    cv.fill(E(ix + iw * 0.7, iy + ih * 0.4, 3, 3), hx('#fff1c2'))
    for x in range(ix, ix + iw):
        h1 = int(ih * 0.55 + 3 * (((x - ix) * 37) % 7) / 7.0 - (x - ix) * 0.15)
        h2 = int(ih * 0.75 - 2 * (((x - ix) * 13) % 5) / 5.0)
        for y in range(iy + max(0, h1), iy + ih):
            cv.put(x, y, P['sage'] if y < iy + h2 else P['teal'])
    cv.fill(ROW(y0 + h, range(x0 + 1, x0 + w + 1)), (30, 16, 24, 90))

def cabinet(cv, x0, y0, w=36, h=40):
    body = R(x0, y0, w, h)
    paint(cv, body, P['slate'], band=0.8, hi_f=0.25)
    for k in range(3):
        dy = y0 + 3 + k * 12
        paint(cv, R(x0 + 3, dy, w - 6, 10), P['slate_light'], band=0.7, hi_f=0.2, ink_color=dk(P['slate'], 0.4))
        cv.fill(R(x0 + w // 2 - 3, dy + 4, 6, 2), P['steel'])
        cv.fill(R(x0 + 6, dy + 2, 5, 2), P['paper'])
    paint(cv, R(x0 + 4, y0 - 8, 9, 8), P['cream'], band=0.5)
    for a, b in E(x0 + 8.5, y0 - 11, 6, 4.5):
        cv.put(a, b, P['leaf'] if (a * 2 + b) % 3 else P['leaf_light'])
    paint(cv, R(x0 + 20, y0 - 12, 10, 12), P['teal'], band=0.7)
    cv.fill(R(x0 + 21, y0 - 10, 8, 2), P['cream'])

def big_plant(cv, x0, y0, w=44, h=62):
    leaves = [(x0 + 22, y0 + 10, 9, 6), (x0 + 11, y0 + 18, 9, 5.5), (x0 + 33, y0 + 19, 9, 5.5), (x0 + 16, y0 + 30, 8, 5),
              (x0 + 30, y0 + 31, 8, 5), (x0 + 22, y0 + 22, 8, 6), (x0 + 6, y0 + 30, 6, 4), (x0 + 38, y0 + 30, 6, 4)]
    for lx, ly, rx, ry in leaves:
        cv.fill(LINE(x0 + 22, y0 + h - 22, lx, ly + ry * 0.6, 1), P['leaf_dark'])
    for k, (lx, ly, rx, ry) in enumerate(leaves):
        m = E(lx, ly, rx, ry)
        m -= clip(m, lambda a, b: (a - lx) * (1 if k % 2 else -1) > 2 and (b - ly) % 3 == 0)  # monstera slits
        paint(cv, m, P['leaf'] if k % 3 else P['leaf_light'], band=0.55, hi_f=0.25)
        cv.fill(clip(m, lambda a, b: b == int(ly)), P['leaf_dark'])
    pot = RR(x0 + 10, y0 + h - 22, 24, 22, 3)
    paint(cv, pot, P['cream'], band=0.65, hi_f=0.25)
    cv.fill(R(x0 + 10, y0 + h - 16, 24, 3), P['teal'])
    cv.fill(ROW(y0 + h - 22, range(x0 + 10, x0 + 34)), hx('#4a3426'))

def rug(cv, x0, y0, w, h):
    m = RR(x0, y0, w, h, 3)
    paint(cv, m, P['sage'], band=0, rim=False, hi=False, ink_color=dk(P['sage_dark'], 0.4))
    for x, y in m:
        bx, by = min(x - x0, x0 + w - 1 - x), min(y - y0, y0 + h - 1 - y)
        b = min(bx, by)
        if b in (2, 3):
            cv.put(x, y, P['cream'] if (x + y) % 4 else P['teal'])
        elif b == 5:
            cv.put(x, y, P['teal'])
        elif b > 6:
            u, v = (x - x0) % 12, (y - y0) % 12
            if abs(u - 6) + abs(v - 6) == 4:
                cv.put(x, y, P['sage_dark'])
            elif (x + y) % 2 == 0 and abs(u - 6) + abs(v - 6) < 2:
                cv.put(x, y, P['cream'])
    for x in range(x0 + 3, x0 + w - 3, 2):
        cv.put(x, y0 + h, P['cream'])

def sun_patch(cv, wx, ytop, ybottom, skew=26, w=70):
    for y in range(ytop, ybottom):
        t = (y - ytop) / float(ybottom - ytop)
        xa = int(wx + skew * t); xb = int(wx + w + skew * t)
        for x in range(xa, xb):
            k = (x - xa) / float(max(1, xb - xa))
            if abs(k - 0.25) < 0.02 or abs(k - 0.5) < 0.02 or abs(k - 0.75) < 0.02:
                continue
            a = 40 if (x + y) % 2 == 0 or t < 0.75 else 0
            cv.put(x, y, (255, 236, 190, a))

def wall_band(cv, w, seed, wall_h=124):
    bricks(cv, 0, 8, w, wall_h - 8, seed)
    beam_and_baseboard(cv, 0, w, 8, wall_h, 8)

ROOM_W, ROOM_H, WALL_H, FLOOR_Y = 448, 288, 124, 132

def room_shell():
    cv = Canvas(ROOM_W, ROOM_H)
    floor(cv, 0, FLOOR_Y, ROOM_W, ROOM_H - FLOOR_Y, 'room-floor')
    wall_band(cv, ROOM_W, 'room-wall', WALL_H)
    for wx in (20, 296):
        window(cv, wx, 20, seed='win-%d' % wx)
        sun_patch(cv, wx + 4, FLOOR_Y, FLOOR_Y + 70)
    bookshelf(cv, 128, 36, seed='shelf-a')
    framed_art(cv, 214, 34)
    cabinet(cv, 212, 92)
    big_plant(cv, 392, 72)
    big_plant(cv, -12, 74)
    for cx in (118, 268, 410):
        pendant(cv, cx, 8, 14)
    return cv

def wall_tile():
    cv = Canvas(64, FLOOR_Y)
    wall_band(cv, 64, 'tile-wall', WALL_H)
    return cv

def floor_tile():
    cv = Canvas(48, 32)
    floor(cv, 0, 0, 48, 32, 'tile-floor', period=48)
    return cv

def decor(name):
    sizes = {'window': (96, 100), 'bookshelf': (72, 100), 'pendant': (40, 44), 'plant': (48, 66), 'art': (44, 34), 'cabinet': (40, 56), 'rug': (208, 120)}
    w, h = sizes[name]
    cv = Canvas(w, h)
    if name == 'window':
        window(cv, 4, 3, seed='decor-window')
    elif name == 'bookshelf':
        bookshelf(cv, 2, 2, seed='decor-shelf')
    elif name == 'pendant':
        pendant(cv, 20, 0, 14)
    elif name == 'plant':
        big_plant(cv, 2, 2)
    elif name == 'art':
        framed_art(cv, 2, 2)
    elif name == 'cabinet':
        cabinet(cv, 2, 14)
    elif name == 'rug':
        rug(cv, 2, 2, 204, 114)
    return cv

# ---------------------------------------------------------------- status symbols and tab accents
def status_icons():
    out = {}
    cv = Canvas(16, 16)
    paint(cv, E(8, 8, 6.5, 6.5), P['teal_light'], band=0.6, hi_f=0.35)
    cv.fill(POLY([(6, 4.5), (11.5, 8), (6, 11.5)]), P['cream'])
    cv.put(6, 5, (255, 255, 255, 255))
    out['claimed'] = cv
    cv = Canvas(16, 16)
    paint(cv, POLY([(8, 0.8), (15.2, 8), (8, 15.2), (0.8, 8)]), P['amber'], band=0.6, hi_f=0.35)
    cv.fill(R(4, 7, 2, 2) | R(7, 7, 2, 2) | R(10, 7, 2, 2), hx('#3a2412'))
    out['awaiting-review'] = cv
    cv = Canvas(16, 16)
    ring = E(8, 8, 6.5, 6.5) - E(8, 8, 3.6, 3.6)
    paint(cv, ring, P['steel'], band=0.6, hi_f=0.35, ink_color=dk(P['slate'], 0.4))
    cv.fill(E(8, 8, 3.6, 3.6), (243, 233, 210, 200))
    cv.fill(R(6, 7, 4, 2), P['slate'])
    out['no-claim'] = cv
    cv = Canvas(16, 16)
    paint(cv, RR(1, 1, 14, 14, 3), P['terracotta'], band=0.6, hi_f=0.3)
    paint(cv, E(8, 8, 5, 5), P['cream'], band=0, ink_color=dk(P['terracotta'], 0.5))
    cv.fill(R(8, 5, 1, 4) | R(9, 8, 2, 1), INK)
    cv.put(8, 8, P['terracotta'])
    out['stale'] = cv
    return out

def tab_accents():
    out = {}
    cv = Canvas(48, 6)
    paint(cv, R(0, 0, 48, 6), P['wood'], ink=False, band=0.6, rim=False, hi_f=0.3)
    wood_grain(cv, R(0, 1, 48, 4), P['wood'], 'tab-trim')
    cv.fill(ROW(0, range(48)), P['wood_light']); cv.fill(ROW(5, range(48)), P['wood_deep'])
    out['tab-trim'] = cv
    cv = Canvas(48, 4)
    for x in range(48):
        cv.put(x, 0, lt(P['teal_light'], 0.35)); cv.put(x, 1, P['teal_light'])
        cv.put(x, 2, P['teal'] if x % 2 else P['teal_light']); cv.put(x, 3, P['teal'])
    out['tab-selected'] = cv
    cv = Canvas(14, 14)
    cv.fill(LINE(3, 12, 9, 4, 1), P['leaf_dark'])
    for (lx, ly, rx, ry) in ((4.5, 7.5, 3, 2.2), (9.5, 9, 3, 2.2), (9, 3.5, 2.6, 2.2)):
        paint(cv, E(lx, ly, rx, ry), P['leaf_light'], band=0.55, hi_f=0.3)
    out['tab-sprig'] = cv
    cv = Canvas(20, 14)
    paint(cv, RR(1, 1, 18, 12, 4), P['cream'], band=0.7, hi_f=0.3, ink_color=dk(P['wood_dark'], 0.4))
    out['tab-count'] = cv
    return out

# ---------------------------------------------------------------- deterministic character plan
CUE_RULES = [
    {'cue': 'headset', 'words': ['support', 'customer', 'service', 'representative', 'helpdesk', 'success', 'reception', 'concierge']},
    {'cue': 'tie', 'words': ['sales', 'account', 'business', 'marketing', 'partnerships', 'finance', 'legal', 'executive']},
    {'cue': 'magnifier', 'words': ['qa', 'quality', 'test', 'tester', 'testing', 'verification', 'audit', 'auditor', 'inspector']},
    {'cue': 'headphones', 'words': ['sound', 'audio', 'music', 'composer', 'podcast', 'voice']},
    {'cue': 'stylus', 'words': ['design', 'designer', 'artist', 'art', 'illustrator', 'animator', 'animation', 'ux', 'ui', 'texture', 'modeler', 'graphic', 'web', 'website', 'visual', 'creative', 'pixel']},
    {'cue': 'badge', 'words': ['engineer', 'engineering', 'developer', 'development', 'programmer', 'software', 'network', 'networking', 'devops', 'infrastructure', 'technician', 'it']},
    {'cue': 'clipboard', 'words': ['planner', 'planning', 'manager', 'management', 'coordinator', 'lead', 'director', 'producer', 'operations', 'administrator', 'scheduler', 'project']},
    {'cue': 'notebook', 'words': ['writer', 'writing', 'editor', 'content', 'copywriter', 'documentation', 'author', 'journalist']},
    {'cue': 'glasses', 'words': ['data', 'analyst', 'analytics', 'research', 'researcher', 'scientist', 'economist', 'systems']},
]
FALLBACK_CUES = ['badge', 'notebook', 'glasses']

def words(text):
    t = unicodedata.normalize('NFKC', text or '').casefold()
    return re.findall(r'[a-z0-9]+', t)

def norm(text):
    return re.sub(r'\s+', ' ', unicodedata.normalize('NFKC', text or '').strip()).casefold()

def choose_cues(role, department, digest):
    found, slots = [], set()
    for source in (words(role), words(department)):
        for rule in CUE_RULES:
            cue = rule['cue']
            if cue in found or not set(rule['words']) & set(source):
                continue
            if CUES[cue] in slots:
                continue
            found.append(cue); slots.add(CUES[cue])
            if len(found) == 2:
                return found, 'lexicon'
    if found:
        return found, 'lexicon'
    return [FALLBACK_CUES[digest[10] % len(FALLBACK_CUES)]], 'fallback'

def hair_color_for(skin, byte):
    """Pick the seeded hair colour, stepping forward until it contrasts with the skin tone."""
    s = hx(skin)
    for k in range(len(HAIR_COLORS)):
        h = HAIR_COLORS[(byte + k) % len(HAIR_COLORS)]
        if abs(lum(hx(h)) - lum(s)) >= 45:
            return h
    return HAIR_COLORS[0]

def plan_character(employee_id, role, department):
    key = '|'.join([employee_id.strip(), norm(role), norm(department), GENERATOR_VERSION])
    d = hashlib.sha256(key.encode('utf-8')).digest()
    cues, cue_source = choose_cues(role, department, d)
    top_i = d[4] % len(TOP_COLORS)
    acc_i = (top_i + 2 + d[9] % (len(TOP_COLORS) - 3)) % len(TOP_COLORS)
    glasses = None
    if 'glasses' in cues or d[17] % 6 == 0:
        glasses = GLASSES[d[18] % len(GLASSES)]
    return {
        'seed_input': key, 'seed_sha256': d.hex(),
        'skin': SKIN[d[0] % len(SKIN)], 'hair': HAIR_STYLES[d[1] % len(HAIR_STYLES)],
        'hair_color': hair_color_for(SKIN[d[0] % len(SKIN)], d[2]), 'top': TOP_STYLES[d[3] % len(TOP_STYLES)],
        'top_color': TOP_COLORS[top_i], 'accent': TOP_COLORS[acc_i],
        'bottom_color': BOTTOM_COLORS[d[5] % len(BOTTOM_COLORS)], 'shoes': SHOE_COLORS[d[6] % len(SHOE_COLORS)],
        'face': {'eyes': EYES[d[11] % len(EYES)], 'brows': BROWS[d[12] % len(BROWS)], 'mouth': MOUTHS[d[13] % len(MOUTHS)],
                 'iris': IRIS[d[19] % len(IRIS)], 'blush': d[14] % 3 == 0, 'freckles': d[15] % 6 == 0},
        'facial': FACIAL[d[16] % len(FACIAL)],
        'glasses': glasses, 'glasses_color': GLASS_COLORS[d[20] % len(GLASS_COLORS)],
        'cues': cues, 'cue_source': cue_source,
    }

CHOICE_KEYS = ('skin', 'hair', 'hair_color', 'top', 'top_color', 'accent', 'bottom_color', 'shoes', 'face', 'facial', 'glasses', 'glasses_color', 'cues', 'cue_source')
PORTRAIT_BOX = (24, 0, 48, 48)

def comment_for(c, employee_id):
    return ('Generated by assets/workplace/rooms/source/kit.py %s from employee id, recorded role and department; original CC0 1.0 pixel art; '
            'not a likeness and not the employee\'s own choice. Parts: %s' % (GENERATOR_VERSION, json.dumps({k: c[k] for k in CHOICE_KEYS}, sort_keys=True)))

def compose(employee_id, role, department):
    c = plan_character(employee_id, role, department)
    seated = draw_character(c)
    portrait = seated.crop(*PORTRAIT_BOX)
    return seated, portrait, c

def placeholder():
    c = {'neutral': True, 'skin': '#b9bfc4', 'hair_color': '#8d969d', 'top': 'tee', 'top_color': '#8d969d', 'accent': '#a3abb1',
         'bottom_color': '#6f777e', 'shoes': '#5f676e', 'cues': [], 'hair': 'short'}
    return draw_character(c)

EXAMPLES = [
    ('example-0101', 'Customer Support Representative', 'Support'),
    ('example-0102', 'Account Executive', 'Sales'),
    ('example-0103', 'Website Designer', 'Web Design'),
    ('example-0104', 'Software Engineer', 'Engineering'),
    ('example-0105', 'Quality Assurance Engineer', 'Quality'),
    ('example-0106', 'Game Sound Engineer', 'Audio'),
    ('example-0107', 'Project Planner', 'Planning'),
    ('example-0108', 'Pixel Artist and Animator', 'Art'),
    ('example-0109', 'Data Analyst', ''),
    ('example-0110', 'Pastry Chef', 'Kitchen'),
    ('example-0111', 'Technical Writer', 'Documentation'),
    ('example-0112', 'Operations Manager', 'Operations'),
]

def seat_canvas(seated=None, occupied=True):
    cv = Canvas(SEAT, SEAT)
    if occupied:
        back, desk_layer = workstation(True)
        cv.blit(back); cv.blit(desk_layer)
        if seated is not None:
            cv.blit(seated)
    else:
        cv.blit(workstation(False))
    return cv

def room_mockup():
    """Populated preview room: shell + extra floor + two 2x2 modules (6 people, 2 vacant)."""
    W, H = ROOM_W, 336
    cv = Canvas(W, H)
    floor(cv, 0, ROOM_H - 8, W, H - ROOM_H + 8, 'mock-floor')
    cv.blit(room_shell())
    for mx in (16, 232):
        rug(cv, mx - 4, 186, 208, 140)
    people = [compose(eid, role, dept)[0] for eid, role, dept in EXAMPLES[:8]]
    slots = [(16, 112), (116, 112), (16, 216), (116, 216), (232, 112), (332, 112), (232, 216), (332, 216)]
    vacant = {3, 6}
    k = 0
    for i, (x, y) in enumerate(slots):
        if i in vacant:
            cv.blit(seat_canvas(occupied=False), x, y)
        else:
            cv.blit(seat_canvas(people[k]), x, y); k += 1
    return cv

def part_sheet():
    """Editing reference: every hair style, top style, face option and cue on one neutral base."""
    base = dict(plan_character('part-sheet', 'Reference', ''))
    base.update({'skin': SKIN[2], 'hair_color': HAIR_COLORS[3], 'top_color': TOP_COLORS[0], 'accent': TOP_COLORS[3], 'glasses': None, 'facial': 'none', 'cues': []})
    cells = []
    for h in HAIR_STYLES:
        c = dict(base, hair=h); cells.append(draw_character(c).crop(*PORTRAIT_BOX))
    for t in TOP_STYLES:
        c = dict(base, top=t, hair='short'); cells.append(draw_character(c).crop(24, 0, 48, 56))
    for f in ('beard', 'stubble', 'mustache', 'goatee'):
        c = dict(base, facial=f, hair='short'); cells.append(draw_character(c).crop(*PORTRAIT_BOX))
    for e in EYES:
        c = dict(base, hair='short', face=dict(base['face'], eyes=e)); cells.append(draw_character(c).crop(*PORTRAIT_BOX))
    for cue in sorted(CUES):
        c = dict(base, hair='short', cues=[cue], glasses=('square' if cue == 'glasses' else None)); cells.append(draw_character(c).crop(20, 0, 56, 56))
    cw, ch, per = 60, 60, 12
    rows = (len(cells) + per - 1) // per
    cv = Canvas(cw * per, ch * rows)
    for i, cell in enumerate(cells):
        cv.blit(cell, (i % per) * cw + (cw - cell.w) // 2, (i // per) * ch + (ch - cell.h) // 2)
    return cv

# ---------------------------------------------------------------- build
def sha_bytes(b):
    return hashlib.sha256(b).hexdigest()

def write_bytes(path, b):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b)

SVG_MAX_AREA = 128 * 128  # large backdrops ship as PNG only; an SVG of 1px runs would be megabytes

def emit(rel_base, cv, label, comment):
    png = png_bytes(cv)
    write_bytes(ROOT / (rel_base + '.png'), png)
    e = {'file': rel_base + '.png', 'width': cv.w, 'height': cv.h, 'sha256': sha_bytes(png)}
    stale = ROOT / (rel_base + '.svg')
    if cv.w * cv.h <= SVG_MAX_AREA:
        svg = svg_text(cv, label, comment).encode('utf-8')
        write_bytes(stale, svg)
        e.update({'svg': rel_base + '.svg', 'svg_sha256': sha_bytes(svg)})
    elif stale.exists():
        stale.unlink()
    return e

PREVIEW_CSS = '''body{margin:0;background:#2a211d;color:#f3e9d2;font:15px/1.4 "Segoe UI",system-ui,sans-serif}
main{width:1880px;padding:28px 32px;box-sizing:border-box}
h1{font-size:30px;margin:0 0 4px;color:#f6d9a0}h2{font-size:19px;margin:26px 0 10px;color:#f6d9a0;border-bottom:2px solid #5a3823;padding-bottom:4px}
p{margin:4px 0 10px;color:#d9cbb0}img{image-rendering:pixelated;image-rendering:crisp-edges;display:block}
.row{display:flex;flex-wrap:wrap;gap:18px;align-items:flex-end}.cell{background:#3a2e27;border:2px solid #5a3823;border-radius:8px;padding:10px}
.cell span{display:block;font-size:13px;color:#d9cbb0;margin-top:6px;max-width:300px}.hero{display:flex;gap:24px;align-items:flex-start}
.ref img{image-rendering:auto;width:520px}.small{font-size:12px;color:#bfae92}'''

def preview_html(examples):
    def img(src, w, h, s, alt):
        return '<img src="%s" width="%d" height="%d" alt="%s">' % (src, w * s, h * s, alt)
    o = ['<!doctype html><html lang="en"><head><meta charset="utf-8"><title>V2 rooms sprite kit (%s)</title><style>%s</style></head><body><main>' % (GENERATOR_VERSION, PREVIEW_CSS)]
    o.append('<h1>V2 responsibility rooms - sprite kit (%s)</h1><p>Original CC0 pixel art by Maya (emp-0003), drawn by source/kit.py with outlines, hue-shifted 4-tone ramps and dithering. Shown at integer nearest-neighbour scale. Visual target: OFFICE-DESIGN-002.</p>' % GENERATOR_VERSION)
    o.append('<div class="hero"><div class="cell">%s<span>Populated room mockup at 2x: room shell, rugs, two 2x2 modules, 6 generated people and 2 vacant desks. Room content is department-agnostic; the UI supplies the room name.</span></div>' % img('room-mockup.png', 448, 336, 2, 'Populated room mockup'))
    o.append('<div class="cell ref"><img src="../../redesign-v2/workplace-concept.png" alt="OFFICE-DESIGN-002 concept"><span>Reference: OFFICE-DESIGN-002 concept (isometric). The kit keeps its brick loft, arched windows, shelving, pendants, plants, wood and black-metal desks, chairs and expressive people, redrawn in a front three-quarter view so seats tile into modules.</span></div></div>')
    o.append('<h2>Workstation seat (96x96, 3x)</h2><div class="row">')
    o.append('<div class="cell">%s<span>Layer 1 workstation-back: chair, base, rail, floor shadow</span></div>' % img('../environment/workstation-back.png', 96, 96, 3, 'chair layer'))
    o.append('<div class="cell">%s<span>Layer 2 workstation-desk: wood desk, black frame, monitor, keyboard, lamp, mug, notes</span></div>' % img('../environment/workstation-desk.png', 96, 96, 3, 'desk layer'))
    o.append('<div class="cell">%s<span>Occupied (layers 1+2+character)</span></div>' % img('seat-occupied.png', 96, 96, 3, 'occupied seat'))
    o.append('<div class="cell">%s<span>Vacant: monitor off, lamp off, chair tucked in. Always paired with text "Vacant".</span></div></div>' % img('../environment/workstation-vacant.png', 96, 96, 3, 'vacant seat'))
    o.append('<h2>Generated characters (deterministic, local, no API cost) - seated at 2x with portraits at 2x</h2><div class="row">')
    for e in examples:
        o.append('<div class="cell">%s%s<span>%s<br>%s / %s<br><span class="small">cues: %s (%s)</span></span></div>' % (
            img('seat-%s.png' % e['employee_id'], 96, 96, 2, e['role']), img('../' + e['portrait'], 48, 48, 2, e['role'] + ' portrait'),
            e['employee_id'], e['role'], e['department'] or '(no department)', ', '.join(e['choices']['cues']), e['choices']['cue_source']))
    o.append('<div class="cell">%s%s<span>Neutral placeholder until an approved avatar exists</span></div></div>' % (
        img('../characters/placeholder.png', 96, 96, 2, 'placeholder'), img('../characters/placeholder-portrait.png', 48, 48, 2, 'placeholder portrait')))
    o.append('<h2>Room decor (2x)</h2><div class="row">')
    for k, w, h in (('window', 96, 100), ('bookshelf', 72, 100), ('pendant', 40, 44), ('plant', 48, 66), ('art', 44, 34), ('cabinet', 40, 56)):
        o.append('<div class="cell">%s<span>decor-%s</span></div>' % (img('../environment/decor-%s.png' % k, w, h, 2, k), k))
    o.append('<div class="cell">%s<span>decor-rug (module underlay)</span></div>' % img('../environment/decor-rug.png', 208, 120, 2, 'rug'))
    o.append('<div class="cell">%s<span>wall-tile (repeat x)</span></div>' % img('../environment/wall-tile.png', 64, 132, 2, 'wall tile'))
    o.append('<div class="cell">%s<span>floor-tile (repeat)</span></div></div>' % img('../environment/floor-tile.png', 48, 32, 3, 'floor tile'))
    o.append('<h2>Status symbols (4x, always beside text) and tab accents (4x)</h2><div class="row">')
    for k, label in (('claimed', 'Claimed'), ('awaiting-review', 'Awaiting review'), ('no-claim', 'No claim'), ('stale', 'Stale')):
        o.append('<div class="cell">%s<span>%s</span></div>' % (img('../status/%s.png' % k, 16, 16, 4, label), label))
    for k, w, h in (('tab-trim', 48, 6), ('tab-selected', 48, 4), ('tab-sprig', 14, 14), ('tab-count', 20, 14)):
        o.append('<div class="cell">%s<span>%s</span></div>' % (img('../tabs/%s.png' % k, w, h, 4, k), k))
    o.append('</div><h2>Part sheet (2x): 11 hair styles, 7 tops, facial hair, eyes, 10 role cues</h2>')
    o.append('<div class="cell">%s</div>' % img('../parts/part-sheet.png', 720, 240, 2, 'part sheet'))
    o.append('</main></body></html>')
    return '\n'.join(o) + '\n'

def build():
    files = []
    def add(fid, rel, cv, kind, use, label, layer=None, anchor=None):
        e = emit(rel, cv, label, 'Original CC0 1.0 pixel art from assets/workplace/rooms/source/kit.py (%s). %s' % (GENERATOR_VERSION, use))
        e.update({'id': fid, 'kind': kind, 'use': use})
        if layer is not None:
            e['layer'] = layer
        if anchor is not None:
            e['anchor'] = anchor
        files.append(e)
    add('room-shell', 'environment/room-shell', room_shell(), 'environment', 'Room backdrop (wall band 0-131, floor 132+); department-agnostic; integer scale only.', 'Brick loft room backdrop', anchor=[0, 0])
    add('wall-tile', 'environment/wall-tile', wall_tile(), 'environment', 'Repeat horizontally to widen the wall band.', 'Brick wall tile', anchor=[0, 0])
    add('floor-tile', 'environment/floor-tile', floor_tile(), 'environment', 'Repeat below the room shell when a room needs more floor rows.', 'Wood plank floor tile', anchor=[0, 0])
    for k in ('window', 'bookshelf', 'pendant', 'plant', 'art', 'cabinet', 'rug'):
        add('decor-' + k, 'environment/decor-' + k, decor(k), 'decor', 'Optional decor piece for wider rooms; decorative only.', 'Decor ' + k)
    back, desk_layer = workstation(True)
    add('workstation-back', 'environment/workstation-back', back, 'environment', 'Seat layer 1: chair, chair base, desk rail and floor shadow, drawn first.', 'Workstation chair layer', layer=1, anchor=[0, 0])
    add('workstation-desk', 'environment/workstation-desk', desk_layer, 'environment', 'Seat layer 2: desk, frame, lit monitor, keyboard, mouse, lamp, mug and notes, drawn before the character.', 'Workstation desk layer', layer=2, anchor=[0, 0])
    add('workstation-vacant', 'environment/workstation-vacant', workstation(False), 'environment', 'Complete empty seat (monitor and lamp off, chair tucked in). Always paired with visible text "Vacant".', 'Vacant workstation', anchor=[0, 0])
    for k, cv in status_icons().items():
        add('status-' + k, 'status/' + k, cv, 'status', 'Status symbol; always shown next to its text label, never alone.', 'Status ' + k)
    for k, cv in tab_accents().items():
        add(k, 'tabs/' + k, cv, 'tab-decoration', 'Decorative tab styling; carries no meaning and no department name.', 'Tab accent ' + k)
    ph = placeholder()
    add('character-placeholder', 'characters/placeholder', ph, 'character', 'Neutral seated placeholder (seat layer 3) shown until an approved avatar exists.', 'Neutral placeholder character', layer=3, anchor=[0, 0])
    add('character-placeholder-portrait', 'characters/placeholder-portrait', ph.crop(*PORTRAIT_BOX), 'character', 'Neutral placeholder portrait for detail panels.', 'Neutral placeholder portrait')
    add('part-sheet', 'parts/part-sheet', part_sheet(), 'reference', 'Editing reference for parts.json; not used at runtime.', 'Character part sheet')
    add('room-mockup', 'preview/room-mockup', room_mockup(), 'reference', 'Preview of a populated room; not used at runtime.', 'Populated room mockup')
    pv = ROOT / 'preview'
    occ = seat_canvas(compose(*EXAMPLES[3])[0])
    write_bytes(pv / 'seat-occupied.png', png_bytes(occ))
    parts_doc = {'generator_version': GENERATOR_VERSION, 'seat': [SEAT, SEAT], 'portrait_box': list(PORTRAIT_BOX),
                 'palette': {k: to_hex(v) for k, v in P.items()}, 'skin_tones': SKIN, 'hair_colors': HAIR_COLORS, 'top_colors': TOP_COLORS,
                 'bottom_colors': BOTTOM_COLORS, 'shoe_colors': SHOE_COLORS, 'iris_colors': IRIS,
                 'hair_styles': HAIR_STYLES, 'top_styles': TOP_STYLES, 'eyes': EYES, 'brows': BROWS, 'mouths': MOUTHS,
                 'facial_hair': FACIAL, 'glasses': GLASSES, 'glasses_colors': GLASS_COLORS, 'cue_slots': CUES,
                 'cue_rules': CUE_RULES, 'fallback_cues': FALLBACK_CUES,
                 'seed_bytes': {'skin': 0, 'hair': 1, 'hair_color': 2, 'top': 3, 'top_color': 4, 'bottom_color': 5, 'shoes': 6, 'accent': 9,
                                'fallback_cue': 10, 'eyes': 11, 'brows': 12, 'mouth': 13, 'blush': 14, 'freckles': 15, 'facial': 16,
                                'glasses_chance': 17, 'glasses': 18, 'iris': 19, 'glasses_color': 20},
                 'layer_order': ['back-hair', 'left-arm cue', 'shins and shoes', 'hood', 'neck', 'top and arms', 'torso cue', 'ears', 'head',
                                 'face', 'facial hair', 'front hair', 'brows', 'glasses', 'ear cue', 'right-hand cue'],
                 'note': 'Shapes are code in source/kit.py; this file records every option and the seed byte that picks it.'}
    pj = ROOT / 'parts/parts.json'; write_bytes(pj, (json.dumps(parts_doc, indent=1) + '\n').encode('utf-8'))
    for old in list((ROOT / 'examples').glob('*')) if (ROOT / 'examples').exists() else []:
        old.unlink()
    for old in list((ROOT / 'preview').glob('seat-example-*.png')):
        old.unlink()
    examples = []
    for eid, role, dept in EXAMPLES:
        seated, portrait, c = compose(eid, role, dept)
        com = comment_for(c, eid)
        es = emit('examples/%s-seated' % eid, seated, 'Generated workplace character for %s' % eid, com)
        ep = emit('examples/%s-portrait' % eid, portrait, 'Generated workplace portrait for %s' % eid, com)
        write_bytes(pv / ('seat-%s.png' % eid), png_bytes(seat_canvas(seated)))
        examples.append({'employee_id': eid, 'role': role, 'department': dept, 'generator_version': GENERATOR_VERSION,
                         'seated': es['file'], 'seated_svg': es['svg'], 'portrait': ep['file'], 'portrait_svg': ep['svg'],
                         'choices': {k: c[k] for k in CHOICE_KEYS}, 'seed_sha256': c['seed_sha256'],
                         'sha256': {es['file']: es['sha256'], es['svg']: es['svg_sha256'], ep['file']: ep['sha256'], ep['svg']: ep['svg_sha256']},
                         'license': LICENSE, 'fictional': True})
    write_bytes(ROOT / 'examples/provenance.json', (json.dumps({'note': 'Fictional example employees; not real people and not anyone\'s chosen appearance.', 'examples': examples}, indent=1) + '\n').encode('utf-8'))
    write_bytes(pv / 'kit-sheet.html', preview_html(examples).encode('utf-8'))
    manifest = {
        'version': 3, 'kit': 'v2-responsibility-rooms', 'generator_version': GENERATOR_VERSION, 'contract': 'sprite-kit-manifest-v2.md',
        'license': LICENSE, 'author': 'Maya (emp-0003)', 'source': 'source/kit.py', 'visual_target': 'OFFICE-DESIGN-002 (assets/workplace/redesign-v2/workplace-concept.png)',
        'formats': {'runtime': 'png (primary, RGBA, every file)', 'alternate': 'svg (same pixels as 1px-high rects, crispEdges) for sprites up to 128x128: seats, characters, portraits, status, tabs'},
        'pixel_scale': {'native_unit': 'CSS px at 1x', 'allowed_scales': 'integers only (2x minimum for seats; 2x or 3x on desktop)', 'rendering': 'image-rendering: pixelated'},
        'seat': {'size': [SEAT, SEAT], 'layers': ['workstation-back', 'workstation-desk', 'character'], 'character_offset': [0, 0],
                 'notes': 'Stack the three 96x96 layers at the same origin: chair, desk, then the seated character (which draws nothing over the desk except hands and held cues). Vacant seats use workstation-vacant alone. A module is 2x2 seats; module origin offsets are (0,0),(100,0),(0,104),(100,104).'},
        'module': {'seats': 4, 'arrangement': '2x2', 'gap_native_px': [4, 8], 'underlay': 'decor-rug at (-4,74) is optional'},
        'room': {'shell': 'environment/room-shell.png', 'size': [ROOM_W, ROOM_H], 'floor_y': FLOOR_Y, 'first_seat_row_y': 112, 'extra_floor': 'environment/floor-tile.png', 'extra_wall': 'environment/wall-tile.png'},
        'character': {'seat_grid': [SEAT, SEAT], 'portrait_box': list(PORTRAIT_BOX), 'parts': 'parts/parts.json', 'rules': 'generation-rules.md',
                      'placeholder': 'characters/placeholder.png', 'composer': 'source/kit.py compose',
                      'legacy_avatars': 'Approved assets/workplace/avatars/*-idle.svg (32x48) stay valid; the UI shows them in the portrait frame and seats the neutral body or a generated seat sprite. See generation-rules.md.'},
        'files': files, 'parts_sha256': sha_bytes(pj.read_bytes()), 'examples': 'examples/provenance.json',
        'preview': {'html': 'preview/kit-sheet.html', 'png': 'preview/kit-sheet.png', 'note': 'kit-sheet.png is a screenshot of kit-sheet.html; not runtime.'},
    }
    write_bytes(ROOT / 'manifest.json', (json.dumps(manifest, indent=1) + '\n').encode('utf-8'))
    print('built %d files, %d examples' % (len(files), len(examples)))

def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest='cmd', required=True)
    sub.add_parser('build')
    c = sub.add_parser('compose'); c.add_argument('--employee-id', required=True); c.add_argument('--role', default=''); c.add_argument('--department', default=''); c.add_argument('--out-dir', required=True)
    a = ap.parse_args()
    if a.cmd == 'build':
        build(); return
    seated, portrait, plan = compose(a.employee_id, a.role, a.department)
    safe = re.sub(r'[^A-Za-z0-9._-]', '_', a.employee_id.strip()) or 'employee'
    out = Path(a.out_dir); out.mkdir(parents=True, exist_ok=True)
    com = comment_for(plan, a.employee_id)
    blobs = {
        '%s-seated.png' % safe: png_bytes(seated), '%s-seated.svg' % safe: svg_text(seated, 'Generated workplace character', com).encode('utf-8'),
        '%s-portrait.png' % safe: png_bytes(portrait), '%s-portrait.svg' % safe: svg_text(portrait, 'Generated workplace portrait', com).encode('utf-8'),
    }
    for name in blobs:
        if (out / name).exists():
            sys.exit('refusing to overwrite %s' % (out / name))
    result = {}
    for name, b in blobs.items():
        with open(out / name, 'xb') as f:
            f.write(b)
        result[name] = sha_bytes(b)
    print(json.dumps({'files': result, 'generator_version': GENERATOR_VERSION, 'cues': plan['cues'], 'cue_source': plan['cue_source']}))

if __name__ == '__main__':
    main()
