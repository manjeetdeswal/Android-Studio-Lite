"""Images in the editor: PNG / JPEG / WebP / GIF / BMP files open as pictures, and vector drawables
(res/drawable/*.xml with <vector>) get a live preview next to their XML."""

import math
import os
import re
import tkinter as tk
import xml.etree.ElementTree as ET

from .config import BG_COLOR, SURFACE_COLOR, TEXT_SECONDARY

try:
    from PIL import Image, ImageDraw, ImageTk
except ImportError:          # Pillow is in requirements.txt; without it images show as a message
    Image = ImageDraw = ImageTk = None

IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".ico")
ANDROID = "{http://schemas.android.com/apk/res/android}"
NAMED_COLORS = {"white": "#FFFFFFFF", "black": "#FF000000", "transparent": "#00000000",
                "holo_red_dark": "#FFCC0000", "holo_blue_dark": "#FF0099CC", "darker_gray": "#FFAAAAAA"}
ATTR_COLOR = "#FF757575"          # ?attr/colorControlNormal and friends: Android Studio's preview grey
NUM_RE = re.compile(r"[-+]?(?:\d*\.\d+|\d+\.?)(?:[eE][-+]?\d+)?")


def is_image_file(path):
    return path.lower().endswith(IMAGE_EXTS)


def is_vector_file(path, text):
    return path.lower().endswith(".xml") and "<vector" in text[:2000]


# ----------------------------------------------------------------------------- colours
def parse_color(value, resolve=None, depth=0):
    """'#RGB' / '#ARGB' / '#RRGGBB' / '#AARRGGBB' / '@color/x' / '@android:color/x' / '?attr/x' -> (r, g, b, a)
    or None for 'no colour'."""
    if not value:
        return None
    value = value.strip()
    if value.startswith("@android:color/"):
        value = NAMED_COLORS.get(value.split("/", 1)[1], "#FF888888")
    elif value.startswith("?"):
        value = ATTR_COLOR
    elif value.startswith("@"):
        resolved = resolve(value) if resolve and depth < 5 else None
        if resolved is None:
            return (136, 136, 136, 255)
        return parse_color(resolved, resolve, depth + 1)
    if not value.startswith("#"):
        return None
    h = value[1:]
    if len(h) in (3, 4):
        h = "".join(c * 2 for c in h)
    if len(h) == 6:
        h = "FF" + h
    if len(h) != 8:
        return None
    try:
        a, r, g, b = (int(h[i:i + 2], 16) for i in (0, 2, 4, 6))
    except ValueError:
        return None
    return (r, g, b, a)


# ----------------------------------------------------------------------------- path data
class PathParser:
    """SVG / Android pathData -> list of subpaths (lists of (x, y) points, curves flattened)."""

    def __init__(self, data, steps=12):
        self.s, self.i, self.steps = data, 0, steps

    def _skip(self):
        while self.i < len(self.s) and self.s[self.i] in " ,\t\r\n":
            self.i += 1

    def _num(self):
        self._skip()
        m = NUM_RE.match(self.s, self.i)
        if not m:
            raise ValueError("number expected at %d" % self.i)
        self.i = m.end()
        return float(m.group(0))

    def _flag(self):
        self._skip()
        c = self.s[self.i:self.i + 1]
        if c not in ("0", "1"):
            raise ValueError("arc flag expected at %d" % self.i)
        self.i += 1
        return c == "1"

    def _more(self):
        self._skip()
        return self.i < len(self.s) and (self.s[self.i].isdigit() or self.s[self.i] in "+-.")

    def parse(self):
        subpaths, cur = [], []
        x = y = sx = sy = 0.0
        last_ctrl, last_cmd = None, ""
        cmd = None
        while True:
            self._skip()
            if self.i >= len(self.s):
                break
            c = self.s[self.i]
            if c.isalpha():
                cmd = c
                self.i += 1
            elif cmd is None:
                raise ValueError("path must start with a command")
            elif cmd in "Mm":                          # numbers after M are implicit L
                cmd = "L" if cmd == "M" else "l"
            rel = cmd.islower()
            C = cmd.upper()
            if C == "Z":
                if cur:
                    subpaths.append(cur)
                cur = []
                x, y = sx, sy
                last_ctrl = None
                last_cmd = "Z"
                continue
            if C == "M":
                nx, ny = self._num(), self._num()
                if rel:
                    nx, ny = nx + x, ny + y
                if cur:
                    subpaths.append(cur)
                cur = [(nx, ny)]
                x, y = sx, sy = nx, ny
                last_ctrl = None
            elif C in "LHV":
                if C == "L":
                    nx, ny = self._num(), self._num()
                    if rel:
                        nx, ny = nx + x, ny + y
                elif C == "H":
                    nx, ny = self._num() + (x if rel else 0), y
                else:
                    nx, ny = x, self._num() + (y if rel else 0)
                if not cur:
                    cur = [(x, y)]
                cur.append((nx, ny))
                x, y = nx, ny
                last_ctrl = None
            elif C in "CS":
                if C == "C":
                    x1, y1 = self._num(), self._num()
                    if rel:
                        x1, y1 = x1 + x, y1 + y
                else:
                    x1, y1 = (2 * x - last_ctrl[0], 2 * y - last_ctrl[1]) if last_ctrl and last_cmd in "CS" else (x, y)
                x2, y2, nx, ny = self._num(), self._num(), self._num(), self._num()
                if rel:
                    x2, y2, nx, ny = x2 + x, y2 + y, nx + x, ny + y
                if not cur:
                    cur = [(x, y)]
                for k in range(1, self.steps + 1):
                    t = k / float(self.steps)
                    mt = 1 - t
                    cur.append((mt ** 3 * x + 3 * mt * mt * t * x1 + 3 * mt * t * t * x2 + t ** 3 * nx,
                                mt ** 3 * y + 3 * mt * mt * t * y1 + 3 * mt * t * t * y2 + t ** 3 * ny))
                last_ctrl = (x2, y2)
                x, y = nx, ny
            elif C in "QT":
                if C == "Q":
                    x1, y1 = self._num(), self._num()
                    if rel:
                        x1, y1 = x1 + x, y1 + y
                else:
                    x1, y1 = (2 * x - last_ctrl[0], 2 * y - last_ctrl[1]) if last_ctrl and last_cmd in "QT" else (x, y)
                nx, ny = self._num(), self._num()
                if rel:
                    nx, ny = nx + x, ny + y
                if not cur:
                    cur = [(x, y)]
                for k in range(1, self.steps + 1):
                    t = k / float(self.steps)
                    mt = 1 - t
                    cur.append((mt * mt * x + 2 * mt * t * x1 + t * t * nx, mt * mt * y + 2 * mt * t * y1 + t * t * ny))
                last_ctrl = (x1, y1)
                x, y = nx, ny
            elif C == "A":
                rx, ry, rot = abs(self._num()), abs(self._num()), self._num()
                large, sweep = self._flag(), self._flag()
                nx, ny = self._num(), self._num()
                if rel:
                    nx, ny = nx + x, ny + y
                if not cur:
                    cur = [(x, y)]
                cur.extend(arc_points(x, y, rx, ry, rot, large, sweep, nx, ny, self.steps * 2))
                x, y = nx, ny
                last_ctrl = None
            else:
                raise ValueError("unknown path command %r" % cmd)
            last_cmd = C
        if cur:
            subpaths.append(cur)
        return subpaths


def arc_points(x1, y1, rx, ry, phi_deg, large, sweep, x2, y2, steps):
    """Points along an SVG elliptical arc (endpoint parameterisation), excluding the start point."""
    if rx == 0 or ry == 0 or (x1 == x2 and y1 == y2):
        return [(x2, y2)]
    phi = math.radians(phi_deg)
    cos_p, sin_p = math.cos(phi), math.sin(phi)
    dx, dy = (x1 - x2) / 2.0, (y1 - y2) / 2.0
    x1p, y1p = cos_p * dx + sin_p * dy, -sin_p * dx + cos_p * dy
    lam = (x1p ** 2) / (rx ** 2) + (y1p ** 2) / (ry ** 2)
    if lam > 1:
        rx, ry = rx * math.sqrt(lam), ry * math.sqrt(lam)
    num = rx * rx * ry * ry - rx * rx * y1p * y1p - ry * ry * x1p * x1p
    den = rx * rx * y1p * y1p + ry * ry * x1p * x1p
    coef = math.sqrt(max(num / den, 0)) if den else 0
    if large == sweep:
        coef = -coef
    cxp, cyp = coef * rx * y1p / ry, -coef * ry * x1p / rx
    cx = cos_p * cxp - sin_p * cyp + (x1 + x2) / 2.0
    cy = sin_p * cxp + cos_p * cyp + (y1 + y2) / 2.0

    def angle(ux, uy, vx, vy):
        a = math.atan2(ux * vy - uy * vx, ux * vx + uy * vy)
        return a
    t1 = angle(1, 0, (x1p - cxp) / rx, (y1p - cyp) / ry)
    dt = angle((x1p - cxp) / rx, (y1p - cyp) / ry, (-x1p - cxp) / rx, (-y1p - cyp) / ry)
    if not sweep and dt > 0:
        dt -= 2 * math.pi
    elif sweep and dt < 0:
        dt += 2 * math.pi
    n = max(4, int(steps * abs(dt) / math.pi))
    pts = []
    for k in range(1, n + 1):
        t = t1 + dt * k / n
        px, py = rx * math.cos(t), ry * math.sin(t)
        pts.append((cos_p * px - sin_p * py + cx, sin_p * px + cos_p * py + cy))
    return pts


# ----------------------------------------------------------------------------- rendering
def _matrix_mul(a, b):
    """3x2 affine matrices (a, b, c, d, e, f): x' = a*x + c*y + e, y' = b*x + d*y + f; returns a after b."""
    return (a[0] * b[0] + a[2] * b[1], a[1] * b[0] + a[3] * b[1],
            a[0] * b[2] + a[2] * b[3], a[1] * b[2] + a[3] * b[3],
            a[0] * b[4] + a[2] * b[5] + a[4], a[1] * b[4] + a[3] * b[5] + a[5])


def _group_matrix(el):
    def f(name, default):
        try:
            return float(el.get(ANDROID + name, default))
        except ValueError:
            return default
    px, py = f("pivotX", 0.0), f("pivotY", 0.0)
    sx, sy, rot = f("scaleX", 1.0), f("scaleY", 1.0), math.radians(f("rotation", 0.0))
    tx, ty = f("translateX", 0.0), f("translateY", 0.0)
    # Android: translate(pivot + translate) * rotate * scale * translate(-pivot)
    m = (1, 0, 0, 1, -px, -py)
    m = _matrix_mul((sx, 0, 0, sy, 0, 0), m)
    m = _matrix_mul((math.cos(rot), math.sin(rot), -math.sin(rot), math.cos(rot), 0, 0), m)
    return _matrix_mul((1, 0, 0, 1, px + tx, py + ty), m)


def fill_mask(polys, w, h, evenodd=False):
    """Scanline fill of polygons (pixel coordinates) into a w x h 'L' mask, non-zero or even-odd rule."""
    edges = []
    for poly in polys:
        n = len(poly)
        for i in range(n):
            x0, y0 = poly[i]
            x1, y1 = poly[(i + 1) % n]
            if y0 == y1:
                continue
            d = 1 if y1 > y0 else -1
            if y0 > y1:
                x0, y0, x1, y1 = x1, y1, x0, y0
            edges.append((y0, y1, x0, (x1 - x0) / (y1 - y0), d))
    mask = bytearray(w * h)
    if not edges:
        return Image.frombytes("L", (w, h), bytes(mask))
    edges.sort()
    active, k = [], 0
    for row in range(h):
        yc = row + 0.5
        while k < len(edges) and edges[k][0] <= yc:
            active.append(edges[k])
            k += 1
        active = [e for e in active if e[1] > yc]
        hits = sorted((e[2] + (yc - e[0]) * e[3], e[4]) for e in active if e[0] <= yc)
        wind, start = 0, None
        for x, d in hits:
            before = wind
            wind = (wind + 1) % 2 if evenodd else wind + d
            if before == 0 and wind != 0:
                start = x
            elif before != 0 and wind == 0 and start is not None:
                a, b = max(int(round(start)), 0), min(int(round(x)), w)
                if b > a:
                    mask[row * w + a:row * w + b] = b"\xff" * (b - a)
                start = None
    return Image.frombytes("L", (w, h), bytes(mask))


def render_vector(xml_text, size=192, resolve=None):
    """Render an Android vector drawable. Returns (PIL RGBA image, (width dp, height dp)).
    Raises ValueError with a readable message for XML it can't draw."""
    if Image is None:
        raise ValueError("Pillow is not installed")
    try:
        root = ET.fromstring(xml_text)
    except ET.ParseError as e:
        raise ValueError("XML error: %s" % e)
    if root.tag != "vector":
        raise ValueError("not a <vector> drawable")

    def dim(name):
        m = re.match(r"\s*([\d.]+)", root.get(ANDROID + name, "") or "")
        return float(m.group(1)) if m else None
    vw, vh = dim("viewportWidth"), dim("viewportHeight")
    if not vw or not vh:
        raise ValueError("android:viewportWidth / viewportHeight missing")
    wdp, hdp = dim("width") or vw, dim("height") or vh
    ss = 3                                         # supersampling for smooth edges
    scale = min(size / wdp, size / hdp)
    W, H = max(1, int(round(wdp * scale))), max(1, int(round(hdp * scale)))
    sw, sh = W * ss, H * ss
    base = (sw / vw, 0, 0, sh / vh, 0, 0)
    canvas = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))

    def apply(m, pts):
        return [(m[0] * x + m[2] * y + m[4], m[1] * x + m[3] * y + m[5]) for x, y in pts]

    def gradient_color(path_el, attr):
        for child in path_el:
            if child.tag.endswith("attr") and child.get("name") == "android:" + attr:
                for g in child:
                    for key in ("startColor", "centerColor", "endColor"):
                        if g.get(ANDROID + key):
                            return g.get(ANDROID + key)
                    for item in g:
                        if item.get(ANDROID + "color"):
                            return item.get(ANDROID + "color")
        return None

    def draw(el, m, alpha):
        for child in el:
            tag = child.tag
            if tag == "group":
                draw(child, _matrix_mul(m, _group_matrix(child)), alpha)
            elif tag == "path":
                data = child.get(ANDROID + "pathData")
                if not data:
                    continue
                if data.startswith("@"):
                    raise ValueError("pathData from a string resource isn't supported in the preview")
                subpaths = [apply(m, sp) for sp in PathParser(data).parse()]
                fill = parse_color(child.get(ANDROID + "fillColor") or gradient_color(child, "fillColor"), resolve)
                if fill and fill[3]:
                    fa = float(child.get(ANDROID + "fillAlpha", 1) or 1) * alpha
                    mask = fill_mask([sp for sp in subpaths if len(sp) > 2], sw, sh,
                                     evenodd=child.get(ANDROID + "fillType") == "evenOdd")
                    layer = Image.new("RGBA", (sw, sh), fill[:3] + (int(fill[3] * fa),))
                    canvas.alpha_composite(Image.composite(layer, Image.new("RGBA", (sw, sh)), mask))
                stroke = parse_color(child.get(ANDROID + "strokeColor"), resolve)
                width = float(child.get(ANDROID + "strokeWidth", 0) or 0)
                if stroke and stroke[3] and width > 0:
                    sa = float(child.get(ANDROID + "strokeAlpha", 1) or 1) * alpha
                    mask = Image.new("L", (sw, sh), 0)
                    md = ImageDraw.Draw(mask)
                    px = max(1, int(round(width * math.sqrt(abs(m[0] * m[3] - m[1] * m[2])))))
                    for sp in subpaths:
                        if len(sp) > 1:
                            md.line(sp, fill=255, width=px, joint="curve")
                    layer = Image.new("RGBA", (sw, sh), stroke[:3] + (int(stroke[3] * sa),))
                    canvas.alpha_composite(Image.composite(layer, Image.new("RGBA", (sw, sh)), mask))
    try:
        draw(root, base, float(root.get(ANDROID + "alpha", 1) or 1))
    except (ValueError, IndexError, ZeroDivisionError) as e:
        raise ValueError("pathData: %s" % e)
    img = canvas.resize((W, H), Image.LANCZOS)
    tint = parse_color(root.get(ANDROID + "tint"), resolve)
    if tint:                                       # tint = SRC_IN: colour from the tint, shape from the drawing
        tinted = Image.new("RGBA", img.size, tint[:3] + (255,))
        tinted.putalpha(img.getchannel("A").point(lambda a: a * tint[3] // 255))
        img = tinted
    return img, (wdp, hdp)


def checkerboard(w, h, cell=8, dark=False):
    a, b = ((58, 59, 62), (48, 49, 52)) if dark else ((255, 255, 255), (228, 230, 234))
    img = Image.new("RGB", (w, h), a)
    d = ImageDraw.Draw(img)
    for y in range(0, h, cell):
        for x in range((y // cell) % 2 * cell, w, cell * 2):
            d.rectangle([x, y, x + cell - 1, y + cell - 1], fill=b)
    return img


# ----------------------------------------------------------------------------- widgets
class VectorPreview(tk.Frame):
    """Live preview of the vector drawable being edited (right side of its editor tab)."""

    def __init__(self, editor):
        super().__init__(editor, bg=SURFACE_COLOR, width=editor.ide.px(230))
        self.editor, self.ide = editor, editor.ide
        self.grid_propagate(False)
        tk.Label(self, text="Preview", bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=self.ide.uf(9, "bold")).pack(
            anchor="w", padx=10, pady=(8, 4))
        self.image_label = tk.Label(self, bg=SURFACE_COLOR)
        self.image_label.pack(pady=6)
        self.info = tk.Label(self, text="", bg=SURFACE_COLOR, fg=TEXT_SECONDARY, font=self.ide.uf(9), justify="left",
                             wraplength=self.ide.px(210))
        self.info.pack(padx=10, anchor="w")
        self._job = None
        self.ok = False                # last render worked (used by tests)

    def schedule(self, delay=400):
        if self._job is not None:
            self.after_cancel(self._job)
        self._job = self.after(delay, self.render)

    def render(self):
        self._job = None
        from . import config
        size = self.ide.px(180)
        try:
            img, (wdp, hdp) = render_vector(self.editor.text.get("1.0", "end-1c"), size, self._resolve)
        except ValueError as e:
            self.ok = False
            self.image_label.configure(image="")
            self.info.configure(text="Can't preview: %s" % e)
            return
        back = checkerboard(img.width, img.height, dark=config.UI_THEME == "Dark").convert("RGBA")
        back.alpha_composite(img)
        self.photo = ImageTk.PhotoImage(back, master=self)
        self.image_label.configure(image=self.photo)
        self.info.configure(text="%g × %g dp" % (wdp, hdp))
        self.ok = True

    def destroy(self):
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
        super().destroy()

    def _resolve(self, ref):
        """@color/name -> its value from the project's colors.xml (via the symbol index)."""
        m = re.match(r"@(?:\w+:)?color/(\w+)", ref)
        index = getattr(self.ide, "symbol_index", None)
        if not m or not index:
            return None
        for path, ln, col in index["res"].get(("color", m.group(1)), []):
            try:
                with open(path, encoding="utf-8", errors="replace") as f:
                    line = f.read().split("\n")[ln - 1]
            except (OSError, IndexError):
                continue
            v = re.search(r">\s*([^<\s]+)\s*<", line)
            if v:
                return v.group(1)
        return None


class ImageTab(tk.Frame):
    """A picture in an editor tab. Has the same methods the IDE calls on code tabs."""

    def __init__(self, master, ide, path):
        super().__init__(master, bg=BG_COLOR)
        self.ide, self.path = ide, path
        self.text = tk.Text(self)              # never shown: keeps code that reads tab.text working
        self.text.configure(state="disabled")
        self.words, self.lang, self.encoding, self.newline = set(), None, "binary", "\n"
        self.change_marks = {}
        self.label = tk.Label(self, bg=BG_COLOR)
        self.label.place(relx=0.5, rely=0.45, anchor="center")
        self.info = tk.Label(self, bg=BG_COLOR, fg=TEXT_SECONDARY, font=ide.uf(10))
        self.info.place(relx=0.5, rely=1.0, anchor="s", y=-12)
        self.size_text = ""
        self.mtime = self.disk_mtime()
        self.bind("<Configure>", lambda e: self._schedule_draw())
        self._job = None
        self.load()

    def load(self):
        self.image, error = None, None
        if Image is None:
            error = "Pillow is not installed"
        else:
            try:
                with Image.open(self.path) as im:
                    im.load()
                    self.image = im.convert("RGBA")
                    fmt = im.format or os.path.splitext(self.path)[1][1:].upper()
            except (OSError, ValueError) as e:
                error = str(e)
        if self.image is None:
            self.size_text = "Can't show this image: %s" % error
        else:
            kb = os.path.getsize(self.path) / 1024.0
            self.size_text = "%d × %d px   %s   %.1f KB" % (self.image.width, self.image.height, fmt, kb)
        self.info.configure(text=self.size_text)
        self._schedule_draw()

    def _schedule_draw(self):
        if self._job is None:
            self._job = self.after_idle(self.draw)

    def draw(self):
        self._job = None
        if self.image is None:
            return
        from . import config
        w = max(self.winfo_width() - 40, 64)
        h = max(self.winfo_height() - 80, 64)
        img = self.image.copy()
        if img.width > w or img.height > h:
            img.thumbnail((w, h))
        elif img.width < 64 and img.height < 64:            # tiny icons: show them bigger, crisp
            k = max(1, int(min(256 / img.width, 256 / img.height)))
            img = img.resize((img.width * k, img.height * k), Image.NEAREST)
        back = checkerboard(img.width, img.height, dark=config.UI_THEME == "Dark").convert("RGBA")
        back.alpha_composite(img)
        self.photo = ImageTk.PhotoImage(back, master=self)
        self.label.configure(image=self.photo)

    # the code-tab interface
    def is_modified(self):
        return False

    def save(self):
        return True

    def reload(self):
        self.mtime = self.disk_mtime()
        self.load()

    def disk_mtime(self):
        try:
            return os.path.getmtime(self.path)
        except OSError:
            return None

    def encoding_label(self):
        return "image"

    def apply_settings(self):
        from . import config
        for w in (self, self.label, self.info):
            w.configure(bg=config.BG_COLOR)
        self.info.configure(fg=config.TEXT_SECONDARY)
        self._schedule_draw()

    def goto(self, line, col=1):
        pass

    def _update_cursor(self):
        self.ide.status_pos.configure(text="")
        self.ide.status_eol.configure(text="")
        self.ide.status_enc.configure(text=self.size_text.split("   ")[0] if self.image is not None else "")
        self.ide.status_indent.configure(text="")

    def redraw_gutter_soon(self):
        pass

    def set_change_marks(self, marks):
        pass

    def set_diagnostics(self, diagnostics):
        pass

    def show_search(self, event=None):
        return "break"

    def _on_key_release(self, event=None):
        pass

    def destroy(self):
        if self._job is not None:
            try:
                self.after_cancel(self._job)
            except tk.TclError:
                pass
        super().destroy()

