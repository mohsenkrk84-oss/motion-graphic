#!/usr/bin/env python3
"""Nemonet 60s educational video renderer.
1080x1920 @30fps, 60s, Persian (RTL) typography, editorial grayscale style.
"""
import os, subprocess, math, time, sys
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageChops
import arabic_reshaper
from bidi.algorithm import get_display
import imageio_ffmpeg

W, H = 1080, 1920
FPS = 30
DUR = 60.0
N_FRAMES = int(DUR * FPS)
BOLD = "IRANYekanWebBold.ttf"
REG = "IRANYekanWebRegular.ttf"
LOGO = "nemonet/app-icon-tide.png"
FPSL = W * 10 / 3

RED = (224, 62, 44)      # warm red
ORANGE = (232, 140, 61)  # muted orange
INK = (32, 32, 32)       # near-black text
INK_SOFT = (74, 74, 74)
PAPER_LIGHT = (241, 238, 231)
DARK = (18, 18, 20)

# ---------------------------------------------------------------- helpers

def ease_out_cubic(x):
    x = np.clip(x, 0, 1)
    return 1 - (1 - x) ** 3

def ease_in_out_cubic(x):
    x = np.clip(x, 0, 1)
    return 4 * x ** 3 if x < 0.5 else 1 - (-2 * x + 2) ** 3 / 2

def smooth(x):
    x = np.clip(x, 0, 1)
    return x * x * (3 - 2 * x)

def ease_out_back(x):
    x = np.clip(x, 0, 1)
    c1 = 1.70158
    c3 = c1 + 1
    return 1 + c3 * (x - 1) ** 3 + c1 * (x - 1) ** 2

def fmt_persian(text, size, font_path, color, alpha=1.0, spacing=0, shadow=None):
    """Render Persian/Arabic text (shape + bidi) onto a transparent RGBA image.
    supports multi-line via \n. Returns image."""
    font = ImageFont.truetype(font_path, size)
    lines = text.split("\n")
    line_imgs = []
    for ln in lines:
        shaped = get_display(arabic_reshaper.reshape(ln))
        dummy = Image.new("RGBA", (8, 8))
        d = ImageDraw.Draw(dummy)
        bbox = d.textbbox((0, 0), shaped, font=font)
        w = max(1, bbox[2] - bbox[0]) + spacing * max(1, len(ln) - 1) + 20
        h = max(1, bbox[3] - bbox[1]) + 20
        img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(img)
        d.text((10 - bbox[0], 10 - bbox[1]), shaped, font=font, fill=color + (int(255 * alpha),))
        line_imgs.append((img, w, h))
    tw = max(w for _, w, _ in line_imgs)
    th = sum(h for _, _, h in line_imgs) + 14 * (len(line_imgs) - 1)
    img = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    y = 0
    for lin_img, lw, lh in line_imgs:
        img.paste(lin_img, ((tw - lw) // 2, y), lin_img)
        y += lh + 14
    if shadow:
        dx, dy, sa = shadow
        a = img.getchannel("A").point(lambda p: int(p * sa))
        sh = Image.new("RGBA", img.size, (0, 0, 0, 0))
        sh.paste((18, 17, 16, 255), (0, 0), a)
        out = Image.new("RGBA", (img.width + 12, img.height + 12 + abs(dy)), (0, 0, 0, 0))
        out.paste(sh, (6, 6 + abs(dy)), sh)
        out.paste(img, (6, 6), img)
        return out
    return img

def fit_persian(text, size, max_w, font_path, color, alpha=1.0, spacing=0, shadow=None):
    size = int(size)
    while size > 22:
        img = fmt_persian(text, size, font_path, color, alpha, spacing, shadow)
        if img.width <= max_w:
            return img, size
        size -= 4
    return img, size

def latin_text(text, size, font_path, color, spacing=6, alpha=1.0):
    """Latin text with letter-spacing, LTR, drawn left-aligned on transparent."""
    font = ImageFont.truetype(font_path, size)
    dummy = Image.new("RGBA", (8, 8))
    d = ImageDraw.Draw(dummy)
    total_w = 0
    boxes = []
    for ch in text:
        bb = d.textbbox((0, 0), ch, font=font)
        w = bb[2] - bb[0]
        boxes.append((ch, w))
        total_w += w + spacing
    total_w -= spacing
    h = size * 2
    img = Image.new("RGBA", (total_w + 20, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    x = 10
    for ch, w in boxes:
        bb = d.textbbox((0, 0), ch, font=font)
        d.text((x - bb[0], h // 2 - (bb[1] + bb[3]) // 2), ch, font=font, fill=color + (int(255 * alpha),))
        x += w + spacing
    return img

def ellipse_mask(size, radius, center):
    """PALE RGBA mask circle."""
    m = Image.new("L", size, 0)
    d = ImageDraw.Draw(m)
    d.ellipse([center[0] - radius, center[1] - radius,
               center[0] + radius, center[1] + radius], fill=255)
    return m

def radial_vignette(size=(W, H), strength=0.5, inner=0.42, outer=0.95):
    y, x = np.mgrid[0:size[1], 0:size[0]]
    cy = size[1] * 0.46
    cx = size[0] * 0.5
    r = np.sqrt((x - cx) ** 2 + (y - cy) ** 2) / (size[1] * 0.62)
    v = np.clip((r - inner) / (outer - inner), 0, 1) ** 2
    v = v * strength
    return Image.fromarray((v * 255).astype(np.uint8), mode="L")

VIGNETTE = radial_vignette(strength=0.42)

def grain_tile(n=256, seed=7):
    rng = np.random.default_rng(seed)
    return (rng.random((n, n), dtype=np.float32) * 255).astype(np.uint8)

GRAIN = grain_tile(256, 7)
_NOISE_FULL = np.tile(GRAIN, (H // 256 + 2, W // 256 + 2))  # (H+512, W+512)

def add_grain(img, amount=0.05, seed=None):
    rng = np.random.default_rng(seed)
    oh = int(rng.integers(0, 255)); ow = int(rng.integers(0, 255))
    crop = _NOISE_FULL[oh:oh + H, ow:ow + W].astype(np.float32)[:, :, None]
    arr = np.array(img.convert("RGB")).astype(np.float32)
    out = arr * (1 - amount * 1.6) + crop * (amount * 1.6)
    out = np.clip(out, 0, 255).astype(np.uint8)
    return Image.fromarray(out)

def apply_vignette_and_grain(img, grain_amount=0.045, vignette=0.42, seed=None):
    im = add_grain(img, grain_amount, seed)
    arr = np.array(im).astype(np.float32)
    v = np.array(VIGNETTE)[:, :, None].astype(np.float32) / 255.0
    arr = arr * (1 - v * vignette)
    arr = np.clip(arr, 0, 255).astype(np.uint8)
    return Image.fromarray(arr)

# ---------------------------------------------------------------- asset mgmt

class Asset:
    def __init__(self, path, zoom_max=1.6):
        self.img = Image.open(path).convert("RGB")
        self.orig_w, self.orig_h = self.img.size
        self.base = max(W / self.orig_w, H / self.orig_h)
        self.zoom_max = zoom_max

    def crop(self, zoom, focus_x=0.5, focus_y=0.5, cx=W / 2, cy=H / 2,
             sway_x=0, sway_y=0, rotate=0.0):
        """Draw image into canvas; focus lands at (cx, cy). Works for zoom<1
        (margins filled with paper color)."""
        s = self.base * zoom
        w = int(self.orig_w * s)
        h = int(self.orig_h * s)
        img = self.img.resize((w, h), Image.LANCZOS)
        px = focus_x * w
        py = focus_y * h
        canvas = Image.new("RGB", (W, H), (238, 235, 227))
        offx = int(cx - px + sway_x)
        offy = int(cy - py + sway_y)
        canvas.paste(img, (offx, offy))
        if rotate:
            canvas = canvas.rotate(rotate, resample=Image.BICUBIC, center=(W / 2, H / 2))
        return canvas

ASSETS = {
    "person": Asset("assets/person.jpg", 1.75),
    "digestive": Asset("assets/digestive.jpg", 1.5),
    "intestine": Asset("assets/intestine_closeup.jpg", 1.6),
    "vessel": Asset("assets/vessel.jpg", 1.5),
    "food": Asset("assets/food.jpg", 1.7),
    "digestive_clean": Asset("assets/digestive_clean.jpg", 1.4),
}

LOGO = Image.open(LOGO).convert("RGBA")

# ---------------------------------------------------------------- text cache

_text_cache = {}
def T(text, size=66, font_path=BOLD, color=INK, alpha=1.0, spacing=0, shadow=None, max_w=900):
    key = (text, size, font_path, color, alpha, spacing, shadow, max_w)
    if key in _text_cache:
        return _text_cache[key]
    out = fit_persian(text, size, max_w, font_path, color, alpha, spacing, shadow)
    _text_cache[key] = out
    return out

def L(text, size=30, font_path=BOLD, color=INK, spacing=10, alpha=1.0, max_w=700):
    key = ("lat", text, size, font_path, color, spacing, alpha, max_w)
    if key in _text_cache:
        return _text_cache[key]
    img = latin_text(text, size, font_path, color, spacing, alpha)
    if img.width > max_w:
        img = img.resize((max_w, int(img.height * max_w / img.width)), Image.LANCZOS)
    _text_cache[key] = img
    return img

def paste_centered(canvas, img, cy, cx=W / 2, alpha=1.0, scale=1.0, rotation=0.0):
    """paste text image centered at (cx, cy). cy = vertical CENTER of image."""
    if scale != 1.0 or rotation:
        img = img.resize((max(1, int(img.width * scale)), max(1, int(img.height * scale))), Image.LANCZOS)
    if rotation:
        img = img.rotate(rotation, resample=Image.BICUBIC, center=(img.width // 2, img.height // 2))
    if alpha < 1.0:
        a = img.getchannel("A").point(lambda p: int(p * alpha))
        img = Image.composite(img, Image.new("RGBA", img.size, (0, 0, 0, 0)), a)
    canvas.paste(img, (int(cx - img.width / 2), int(cy - img.height / 2)), img)

def base_canvas(asset_name, zoom, fx=0.5, fy=0.5, cx=W / 2, cy=H / 2, sway_x=0, sway_y=0):
    asset = ASSETS[asset_name]
    return asset.crop(zoom, fx, fy, cx, cy, sway_x, sway_y)

def thin_line(canvas, pts, color=(90, 90, 90), width=2, alpha=1.0):
    d = ImageDraw.Draw(canvas, "RGBA")
    c = color + (int(255 * alpha),)
    d.line(pts, fill=c, width=width)

def circle_outline(canvas, cx, cy, r, color=(90, 90, 90), width=2, alpha=1.0):
    d = ImageDraw.Draw(canvas, "RGBA")
    c = color + (int(255 * alpha),)
    d.ellipse([cx - r, cy - r, cx + r, cy + r], outline=c, width=width)

def arrow(canvas, x1, y1, x2, y2, color=(90, 90, 90), width=2, alpha=1.0, head=14):
    d = ImageDraw.Draw(canvas, "RGBA")
    c = color + (int(255 * alpha),)
    d.line([(x1, y1), (x2, y2)], fill=c, width=width)
    ang = math.atan2(y2 - y1, x2 - x1)
    p1 = (x2 - head * math.cos(ang - 0.42), y2 - head * math.sin(ang - 0.42))
    p2 = (x2 - head * math.cos(ang + 0.42), y2 - head * math.sin(ang + 0.42))
    d.polygon([(x2, y2), p1, p2], fill=c)

def rounded_rect(canvas, x, y, w, h, radius, outline=(90, 90, 90), width=2, alpha=1.0, fill=None, fill_alpha=1.0):
    d = ImageDraw.Draw(canvas, "RGBA")
    c = outline + (int(255 * alpha),)
    d.rounded_rectangle([x, y, x + w, y + h], radius=radius, outline=c, width=width,
                        fill=(fill + (int(255 * fill_alpha),) if fill else None))

def chip(canvas, text, x_right, y_center, size=30, font_path=BOLD, color=INK,
         dot_color=RED, alpha=1.0, max_w=860):
    """rounded pill label with dot; right-aligned at x_right."""
    img = T(text, size=size, font_path=font_path, color=color, max_w=max_w)[0]
    img = img.convert("RGBA")
    dot_pad = 26
    pad_x = 30
    h = size * 1.9
    w = img.width + pad_x * 2 + dot_pad
    x = x_right - w
    y = y_center - h / 2
    rounded_rect(canvas, x, y, w, h, radius=h / 2, outline=(120, 118, 110), width=2, alpha=alpha * 0.9, fill=(255, 255, 255), fill_alpha=0.42 * alpha)
    d = ImageDraw.Draw(canvas, "RGBA")
    dot_x = x_right - pad_x - 6
    d.ellipse([dot_x - 7, y_center - 7, dot_x + 7, y_center + 7], fill=dot_color + (int(255 * alpha),))
    canvas.paste(img, (int(x_right - pad_x - img.width), int(y_center - img.height / 2)), _alpha_img(img, alpha))

def label_with_line(canvas, text, anchor_x, anchor_y, text_x, text_y, color=(120, 118, 110), alpha=1.0, size=28):
    thin_line(canvas, [(anchor_x, anchor_y), (text_x, text_y)], color=color, width=2, alpha=alpha)
    d = ImageDraw.Draw(canvas, "RGBA")
    d.ellipse([anchor_x - 4, anchor_y - 4, anchor_x + 4, anchor_y + 4], fill=color + (int(255 * alpha),))

def hexagon(canvas, cx, cy, r, color, width=3, alpha=1.0, fill=None, fill_alpha=1.0):
    pts = []
    for i in range(6):
        ang = math.radians(60 * i - 30)
        pts.append((cx + r * math.cos(ang), cy + r * math.sin(ang)))
    d = ImageDraw.Draw(canvas, "RGBA")
    d.polygon(pts, outline=color + (int(255 * alpha),), width=width,
              fill=(fill + (int(255 * fill_alpha),) if fill else None))

def microbe(canvas, cx, cy, length=54, rotation=0.0, color=ORANGE, alpha=1.0, scale=1.0):
    """small rod-shaped microbe with nucleus."""
    w = int(length * scale)
    h = int(length * 0.44 * scale)
    img = Image.new("RGBA", (w + 30, h + 30), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle([15, 15, w + 15, 15 + h], radius=h // 2, outline=color + (int(255 * alpha),), width=3, fill=(255, 250, 240, int(90 * alpha)))
    # nucleus
    d.ellipse([15 + w * 0.28, 15 + h * 0.28, 15 + w * 0.55, 15 + h * 0.72], fill=color + (int(200 * alpha),))
    # internal wiggle
    d.line([(15 + w * 0.62, 15 + h * 0.5), (15 + w * 0.74, 15 + h * 0.36), (15 + w * 0.86, 15 + h * 0.6)], fill=color + (int(190 * alpha),), width=2)
    if rotation:
        img = img.rotate(rotation, resample=Image.BICUBIC, center=(img.width // 2, img.height // 2))
    canvas.paste(img, (int(cx - img.width / 2), int(cy - img.height / 2)), img)

def ethanol_molecule(canvas, cx, cy, size=30, rotation=0.0, color=RED, alpha=1.0, scale=1.0):
    """small ethanol 'Y'-ish molecule: center circle with 3 arms."""
    s = size * scale
    pts = []
    arms = [(math.pi / 2, 1.0), (math.pi / 2 + 2.094, 0.78), (math.pi / 2 - 2.094, 0.78)]
    for base_ang, length in arms:
        ang = base_ang + math.radians(rotation)
        ex = cx + math.cos(ang) * s
        ey = cy + math.sin(ang) * s * length
        d2 = ImageDraw.Draw(canvas, "RGBA")
        d2.line([(cx, cy), (ex, ey)], fill=color + (int(255 * alpha),), width=3)
        d2.ellipse([ex - 5 * scale, ey - 5 * scale, ex + 5 * scale, ey + 5 * scale], fill=color + (int(255 * alpha),))
    d2 = ImageDraw.Draw(canvas, "RGBA")
    d2.ellipse([cx - s * 0.5, cy - s * 0.5, cx + s * 0.5, cy + s * 0.5], outline=color + (int(255 * alpha),), width=3,
               fill=(255, 255, 255, int(90 * alpha)))

# ---------------------------------------------------------------- intro images for layout

def title_shadow():
    return (0, 6, 0.26)

# ---------------------------------------------------------------- scene renderers

def render_scene1(t, canvas_w=W, canvas_h=H):
    """t in [0,8)"""
    s = ASSETS["person"]
    # camera
    push = 0.0
    t_push = 5.45
    if t >= t_push:
        push = ease_in_out_cubic((t - t_push) / 2.55)
    zoom = 1.02 + 0.10 * ease_out_cubic(t / 5.0) + push * 0.62
    sway = 0
    blur_amt = 0.0
    spin = t - 4.0
    if spin > 0 and t < 5.45:
        spin_phase = spin / 1.45
        sway = math.sin(t * 2.3) * 26 * (spin_phase * 1.4)
        blur_amt = 5.0 * spin_phase
    cx, cy = W / 2, H / 2
    focus_x, focus_y = 0.5, 0.385
    if t >= t_push:
        # push toward face: face at image (0.5, 0.385)
        focus_x, focus_y = 0.5, 0.385
        cx = W / 2
        cy = H / 2
    canvas = base_canvas("person", zoom, focus_x, focus_y, cx=cx, cy=cy, sway_x=sway)

    if blur_amt > 0.05:
        canvas = canvas.filter(ImageFilter.GaussianBlur(blur_amt))

    # spin ring ornaments
    if 3.9 < t < 6.3:
        rot = (t - 3.9) * 90
        r = 250 + (t - 3.9) * 130
        alpha = 0.5 * (1 - (t - 3.9) / 2.4)
        if alpha > 0.02:
            arcs = Image.new("RGBA", (canvas.width, canvas.height), (0, 0, 0, 0))
            d = ImageDraw.Draw(arcs)
            for k in range(3):
                start = rot + k * 120
                d.arc([cx - r, H * 0.40 - r + 40, cx + r, H * 0.40 + r + 40], start, start + 70,
                      fill=(120, 120, 120, int(180 * alpha)), width=3)
            canvas.paste(ImageChops.screen(canvas.convert("RGBA"), arcs).convert("RGB"), (0, 0))

    # empty glass (thin-line)
    if t > 1.3:
        a = smooth((t - 1.3) / 0.9)
        draw_glass(canvas, 240, 1330, a, t)

    # alcohol molecule floating from glass
    if t > 4.45 and t < 6.55:
        ft = (t - 4.45) / 2.10
        mol_alpha = smooth(ft * 1.25)
        mol_x = 240 + (560 - 240) * ease_out_cubic(ft)
        mol_y = 1240 - 620 * ease_in_out_cubic(ft)
        draw_molecule(canvas, mol_x, mol_y, 26, ft * 240 + 90, mol_alpha, 1.0)

    # question mark (fades out near end of hook)
    if t > 5.4 and t < 7.5:
        tq = (t - 5.4) / 0.75
        qm = ease_out_back(tq)
        alpha = smooth((t - 5.4) / 0.5) * smooth((7.35 - t) / 0.75)
        if alpha > 0.01:
            qimg = T("؟", size=160, font_path=BOLD, color=(222, 70, 46), max_w=700)[0]
            paste_centered(canvas, qimg, 985, cx=W / 2 - 40, alpha=alpha, scale=0.55 + 0.45 * qm, rotation=-7)

    # hook text
    if t > 0.4:
        tt = smooth((t - 0.4) / 1.15)
        a = tt
        main_img = T("بدون نوشیدن الکل، مست می‌شوی؟!", size=78, font_path=BOLD,
                    color=(28, 28, 30), max_w=890, shadow=(0, 7, 0.30))[0]
        scl = 0.82 + 0.18 * ease_out_cubic((t - 0.4) / 1.15)
        paste_centered(canvas, main_img, 245, alpha=a, scale=scl)
    if t > 1.9:
        a = smooth((t - 1.9) / 0.9)
        sub_img = T("این اتفاق واقعاً ممکن است!", size=38, font_path=REG, color=(64, 63, 60), max_w=760, shadow=(0, 4, 0.26))[0]
        by = 440
        canvas.paste(sub_img.convert("RGBA"), (int(W / 2 - sub_img.width / 2), int(by - sub_img.height / 2)),
                     sub_img.convert("RGBA") if a >= 1 else _alpha_img(sub_img, a))

    return canvas

def _alpha_img(img, a):
    img = img.convert("RGBA")
    al = img.getchannel("A")
    al = al.point(lambda p: int(p * a))
    img.putalpha(al)
    return img

def draw_molecule(canvas, cx, cy, s=26, rotation=0, alpha=1.0, scale=1.0):
    """mini ethanol molecule: center circle + 2 arms (C-C bond) + H."""
    s = s * scale
    d = ImageDraw.Draw(canvas, "RGBA")
    # center circle
    d.ellipse([cx - s, cy - s, cx + s, cy + s], outline=(196, 190, 180, int(255 * alpha)), width=4, fill=(255, 255, 255, int(60 * alpha)))
    # arms
    arms = [(math.radians(-30), 1.55), (math.radians(-170), 1.55), (math.radians(90), 1.35)]
    for ang, length in arms:
        a2 = ang + math.radians(rotation)
        ex = cx + math.cos(a2) * s * length
        ey = cy + math.sin(a2) * s * length
        d.line([(cx + math.cos(a2) * s * 0.92, cy + math.sin(a2) * s * 0.92), (ex, ey)],
               fill=(196, 190, 180, int(255 * alpha)), width=3)
        d.ellipse([ex - 7, ey - 7, ex + 7, ey + 7], fill=(224, 62, 44, int(255 * alpha)),
                  outline=(255, 255, 255, int(255 * alpha)), width=2)

def draw_glass(canvas, cx, cy, alpha=1.0, t=0.0):
    """empty thin-line glass beside the person."""
    d = ImageDraw.Draw(canvas, "RGBA")
    c = (88, 86, 82, int(235 * alpha))
    h = 170; top_w = 118; bot_w = 96
    y0 = cy - h / 2
    y1 = cy + h / 2
    x0 = cx - top_w / 2; x1 = cx + top_w / 2
    x0b = cx - bot_w / 2; x1b = cx + bot_w / 2
    d.polygon([(x0, y0), (x1, y0), (x1b, y1), (x0b, y1)], outline=c, width=4)
    # rim ellipse highlight
    d.ellipse([x0 - 6, y0 - 10, x1 + 6, y0 + 14], outline=c, width=4)
    # thin highlight on the right edge
    d.line([(x1 - 16, y0 + 14), (x1 - 22, y1 - 26)], fill=(235, 230, 220, int(225 * alpha)), width=4)
    # small glint (short vertical highlight inside the glass)
    if 4.0 < t < 5.5:
        glint = max(0, 1 - abs(t - 4.75) / 0.5)
        if glint > 0:
            d.line([(x1 - 18, y0 + 16), (x1 - 18, y1 - 28)], fill=(255, 255, 255, int(225 * glint * alpha)), width=4)

# ---------------------------------------------------------------- scene 2

def render_scene2(t, canvas_w=W, canvas_h=H):
    """t in [0,9)"""
    zoom = 1.06 - 0.06 * smooth(t / 8.5)
    canvas = base_canvas("digestive", zoom, 0.5, 0.54, cx=W / 2, cy=H * 0.53)

    # thin geometric frame ornament
    alpha = smooth((t - 0.3) / 1.0)
    if alpha > 0.02:
        d = ImageDraw.Draw(canvas, "RGBA")
        d.rounded_rectangle([78, 118, W - 78, H - 148], radius=36, outline=(120, 116, 108, int(90 * alpha)), width=2)

    # title
    if t > 1.1:
        tt = smooth((t - 1.1) / 0.9)
        scale = 1.32 - 0.32 * ease_out_cubic((t - 1.1) / 0.9)
        title = T("سندرم تولید خودبه‌خودی الکل", size=74, font_path=BOLD, color=(26, 26, 26), max_w=880, shadow=(0, 8, 0.32))[0]
        paste_centered(canvas, title, 330, alpha=tt, scale=scale)

    # English subtitle
    if t > 2.4:
        tt = smooth((t - 2.4) / 0.8)
        sub = L("Auto-Brewery Syndrome", size=33, font_path=BOLD, color=(72, 71, 68), spacing=8, alpha=tt)
        sub_h = sub.height
        canvas.paste(sub, (int(W / 2 - sub.width / 2), int(452 - sub_h // 2)), sub)
        thin_line(canvas, [(W / 2 - 90, 500), (W / 2 + 90, 500)], color=(120, 116, 108), width=2, alpha=0.7 * tt)

    # small label chip «یک اختلال نادر»
    if t > 3.3:
        tt = smooth((t - 3.3) / 0.8)
        chip(canvas, "یک اختلال نادر", x_right=W - 130, y_center=1757, size=31, color=(34, 33, 30), alpha=tt)

    return canvas

# ---------------------------------------------------------------- scene 3

PARTICLE_HEXES = []
for i in range(11):
    PARTICLE_HEXES.append({
        "x": 0.10 + 0.38 * (i / 11.0),
        "y": 0.325 + 0.145 * (i % 3),
        "r": 18 + 9 * (i % 3),
        "spd": 0.028 + 0.02 * (i % 3),
        "ph": i * 1.7,
        "color": (232, 140, 61) if i % 2 else (205, 88, 52),
    })
MICROBES = []
for i in range(6):
    MICROBES.append({
        "x": 0.11 + 0.38 * (i / 6.0),
        "y": 0.435 + 0.115 * (i % 3),
        "rot": 20 + 50 * ((i * 37) % 10) / 10,
        "spd": 0.018 + 0.014 * (i % 2),
        "ph": i * 2.2,
    })

def render_scene3(t, canvas_w=W, canvas_h=H):
    """t in [0,13)"""
    zoom = 1.10 + 0.24 * smooth(t / 12.5)
    canvas = base_canvas("intestine", zoom, 0.5, 0.5, cx=W / 2, cy=H / 2,
                         sway_x=math.sin(t * 0.36) * 24)

    # title
    if t > 0.5:
        tt = smooth((t - 0.5) / 0.95)
        title = T("ماجرا از روده شروع می‌شود", size=62, font_path=BOLD, color=(240, 236, 228), max_w=860, shadow=(0, 5, 0.45))[0]
        paste_centered(canvas, title, 165, alpha=tt, scale=0.9 + 0.1 * tt)

    # darker gradient strip for text legibility
    strip = Image.new("RGBA", (W, H), (12, 8, 6, 0))
    mask = Image.new("L", (1, H), 0)
    for y in range(H):
        a = int(190 * max(0.0, 1 - y / 640.0))
        mask.putpixel((0, y), a)
    mask = mask.resize((W, H))
    strip.putalpha(mask)
    canvas = Image.alpha_composite(canvas.convert("RGBA"), strip).convert("RGB")

    # 01 carbs
    if t > 2.15:
        tt = smooth((t - 2.15) / 0.55)
        tag(canvas, "01", "کربوهیدرات‌ها", tt, 1000, 640, color=(240, 236, 228))
        arrow(canvas, 880, 648, 620, 600, color=(232, 140, 61), width=2, alpha=0.75 * tt, head=11)
        # carb hexagons
        for i, p in enumerate(PARTICLE_HEXES):
            xt = p["x"] * W + math.sin(p["ph"] + t * 0.9) * 26
            yt = p["y"] * H + math.cos(p["ph"] * 1.7 + t * 0.6) * 20 + 46 * math.sin(t * 0.36)
            # drift from top
            rise = smooth((t - 2.15) / 1.6)
            yt = yt - (1 - rise) * 120
            hex_alpha = 0.9 * tt
            a_ = hex_alpha * (1 if t < 20.0 else smooth((30 - t) / 2.0 * 1.4))
            a_ = min(a_, 1.0)
            if a_ > 0.02:
                hexagon(canvas, xt, yt, p["r"], p["color"], width=4, alpha=min(1.0, a_ + 0.12), fill=(255, 200, 130), fill_alpha=0.65 * a_)

    # 02 fermentation
    if t > 5.9:
        tt = smooth((t - 5.9) / 0.55)
        tag(canvas, "02", "تخمیر میکروبی", tt, 1000, 955, color=(240, 236, 228))
        arrow(canvas, 880, 952, 620, 900, color=(232, 140, 61), width=2, alpha=0.75 * tt, head=11)
        for p in MICROBES:
            xt = p["x"] * W + math.sin(p["ph"] + t * 0.55) * 30
            yt = p["y"] * H - 60 + math.cos(p["ph"] + t * 0.4) * 26
            a_ = tt * smooth((t - 5.9) / 0.55)
            microbe(canvas, xt, yt, 72, p["rot"] + math.sin(t * 0.8 + p["ph"]) * 22, color=ORANGE, alpha=0.95 * a_, scale=1.0)

    # 03 ethanol
    if t > 9.85:
        tt = smooth((t - 9.85) / 0.55)
        tag(canvas, "03", "تولید اتانول", tt, 1000, 1265, color=(240, 236, 228))
        arrow(canvas, 880, 1272, 640, 1190, color=(232, 140, 61), width=2, alpha=0.75 * tt, head=11)
        for i, p in enumerate(PARTICLE_HEXES[:6]):
            xt = p["x"] * W + math.sin(p["ph"] + t * 0.9) * 22
            yt = p["y"] * H + 505 + math.cos(p["ph"] * 1.7 + t * 0.6) * 22
            a_ = smooth((t - 9.85) / 1.2)
            ethanol_molecule(canvas, xt, yt, 34, t * 30 + i * 45, color=RED, alpha=0.95 * a_, scale=1.15)

    # numbering line connecting steps at right edge
    d = ImageDraw.Draw(canvas, "RGBA")
    d.line([(1055, 672), (1055, 1270)], fill=(232, 140, 61, 90), width=2)

    return canvas

_FONTS_CACHE = {}
def _font(size, path=BOLD):
    key = (size, path)
    if key not in _FONTS_CACHE:
        _FONTS_CACHE[key] = ImageFont.truetype(path, size)
    return _FONTS_CACHE[key]

def tag(canvas, num, label, alpha, x_right, y_center, color=(240, 236, 228), max_w=440):
    if alpha <= 0.01:
        return
    d = ImageDraw.Draw(canvas, "RGBA")
    d.ellipse([x_right - 48, y_center - 48, x_right - 0, y_center + 48], outline=(232, 140, 61, int(200 * alpha)), width=2, fill=(10, 8, 8, int(110 * alpha)))
    d.text((x_right - 34, y_center - 19), num, font=_font(20), fill=(240, 220, 160, int(230 * alpha)))
    img = T(label, size=36, font_path=BOLD, color=color, max_w=max_w)[0]
    canvas.paste(img, (int(x_right - 62 - img.width), int(y_center - img.height / 2)), _alpha_img(img, alpha))

# ---------------------------------------------------------------- scene 4

def render_scene4(t, canvas_w=W, canvas_h=H):
    """t in [0,11)"""
    if t < 5.5:
        # vessel view
        zoom = 1.14 + 0.16 * smooth(t / 5.4)
        canvas = base_canvas("vessel", zoom, 0.5, 0.52, cx=W / 2, cy=H / 2, sway_y=math.sin(t * 0.5) * 18)
        # dark vignette gradient strip top
        strip = Image.new("RGBA", (W, H), (10, 6, 5, 0))
        mask = Image.new("L", (1, H), 0)
        for y in range(H):
            mask.putpixel((0, y), int(185 * max(0.0, 1 - y / 560.0)))
        mask = mask.resize((W, H))
        strip.putalpha(mask)
        canvas = Image.alpha_composite(canvas.convert("RGBA"), strip).convert("RGB")
        # flowing ethanol molecules
        for i in range(7):
            p = (t * 0.34 + i * 0.19) % 1.0
            mx = W * 0.46 + math.sin(i * 2.1 + t * 1.1) * 120
            my = H * 0.06 + p * H * 0.86
            ea = (1 if (t < 5.0) else smooth((5.5 - t) / 0.5))
            ethanol_molecule(canvas, mx, my, 20, 45 + i * 53, color=RED, alpha=0.9 * ea, scale=1.05)
        # main title
        if t > 0.35:
            tt = smooth((t - 0.35) / 0.85)
            title = T("الکل وارد خون می‌شود", size=62, font_path=BOLD, color=(242, 238, 230), max_w=860, shadow=(0, 5, 0.45))[0]
            paste_centered(canvas, title, 150, alpha=tt, scale=0.9 + 0.1 * tt)
        thin_line(canvas, [(W / 2 - 70, 205), (W / 2 + 70, 205)], color=(232, 140, 61), width=2, alpha=0.55 * min(1.0, t))
        return canvas
    else:
        # silhouette view (t 5.5..11)
        ts = t - 5.5
        zoom = 1.02 + 0.08 * smooth(ts / 4.8)
        canvas = base_canvas("person", zoom, 0.5, 0.385, cx=W / 2, cy=H / 2)

        badges = [
            ("01", "سرگیجه", 660, ts - 2.15, lambda cx, cy, r, a: _swirl(canvas, cx, cy, r, ts), 2.05),
            ("02", "اختلال تعادل", 890, ts - 3.6,  lambda cx, cy, r, a: _bal(canvas, cx, cy, r), 3.55),
            ("03", "گیجی", 1120, ts - 4.65, lambda cx, cy, r, a: _double(canvas, cx, cy, r, ts), 4.6),
        ]
        for (num, label, y0, phase, draw_fn, show_at) in badges:
            if ts < show_at:
                continue
            tt0 = smooth((ts - show_at) / 0.55)
            # connector line from figure toward badge
            d = ImageDraw.Draw(canvas, "RGBA")
            d.ellipse([855 - 86, y0 - 86, 855 + 86, y0 + 86], outline=(150, 146, 138, int(190 * tt0)), width=2, fill=(255, 255, 255, int(120 * tt0)))
            thin_line(canvas, [(700, y0), (855 - 86, y0)], color=(150, 146, 138), width=2, alpha=0.6 * tt0)
            d.ellipse([700 - 5, y0 - 5, 700 + 5, y0 + 5], fill=(150, 146, 138, int(200 * tt0)))
            draw_fn(855, y0, 46, tt0)
            # label text
            img = T(label, size=33, font_path=BOLD, color=(28, 28, 28), max_w=380)[0]
            canvas.paste(img, (int(855 - img.width / 2), int(y0 + 98)), _alpha_img(img, 0.92 * tt0))
        return canvas

def _swirl(canvas, cx, cy, r, ts):
    d = ImageDraw.Draw(canvas, "RGBA")
    d.ellipse([cx - r * 0.6, cy - r * 0.74, cx + r * 0.6, cy + r * 0.46], outline=(64, 63, 60, 220), width=4)
    d.arc([cx - r * 0.4, cy - r * 0.58, cx + r * 0.4, cy + r * 0.02], 12, 168, fill=(64, 63, 60, 200), width=3)
    for k in range(2):
        rr = r * (1.18 + 0.18 * k)
        start = ts * 190 + k * 180
        d.arc([cx - rr, cy - rr, cx + rr, cy + rr], start % 360, (start + 85) % 360, fill=ORANGE + (225,), width=3)

def _bal(canvas, cx, cy, r):
    d = ImageDraw.Draw(canvas, "RGBA")
    d.polygon([(cx, cy + 52), (cx - 42, cy + 22), (cx + 42, cy + 22)], outline=(64, 63, 60, 215), width=3, fill=(255, 255, 255, 90))
    d.line([(cx - 88, cy + 12), (cx + 88, cy + 12)], fill=(64, 63, 60, 225), width=5)
    d.ellipse([cx - 96, cy + 4, cx - 78, cy + 20], fill=(64, 63, 60, 215))
    d.ellipse([cx + 76, cy + 4, cx + 96, cy + 22], fill=(64, 63, 60, 215))

def _double(canvas, cx, cy, r, ts):
    d = ImageDraw.Draw(canvas, "RGBA")
    w1 = math.sin(ts * 2.3) * 6
    w2 = -math.sin(ts * 2.3) * 6
    d.ellipse([cx - 60 + w1, cy - 34, cx + 4 + w1, cy + 34], outline=(64, 63, 60, 210), width=3, fill=(255, 255, 255, 82))
    d.ellipse([cx - 2 + w2, cy - 34, cx + 62 + w2, cy + 34], outline=(148, 69, 52, 215), width=3, fill=(232, 150, 88, 68))
    d.ellipse([cx - 32 + w1, cy - 10, cx - 6 + w1, cy + 12], outline=(64, 63, 60, 220), width=3)
    d.ellipse([cx + 20 + w2, cy - 10, cx + 40 + w2, cy + 12], outline=(148, 69, 52, 225), width=3)

def chip_right(canvas, text, x_right, y_center, alpha=1.0):
    if alpha <= 0.02:
        return
    img = T(text, size=34, font_path=BOLD, color=(26, 26, 26), max_w=560)[0]
    d = ImageDraw.Draw(canvas, "RGBA")
    pad_l = 24
    w = img.width + pad_l * 2 + 26
    h = img.height + 30
    x = x_right - w
    y = y_center - h / 2
    rounded_rect(canvas, x, y, w, h, radius=h / 2, outline=(120, 118, 110), width=2, alpha=alpha * 0.95, fill=(255, 255, 255), fill_alpha=0.5 * alpha)
    canvas.paste(img, (int(x_right - pad_l - img.width), int(y_center - img.height / 2)), _alpha_img(img, alpha))

def draw_head_symptom(canvas, cx, cy, r, rot, alpha):
    """rotating head: swirl arcs rotating around a head circle."""
    d = ImageDraw.Draw(canvas, "RGBA")
    # head circle
    d.ellipse([cx - r * 0.62, cy - r * 0.72, cx + r * 0.62, cy + r * 0.55], outline=(64, 63, 60, int(225 * alpha)), width=5)
    # eyes closed arc
    d.arc([cx - r * 0.42, cy - r * 0.55, cx + r * 0.42, cy + r * 0.12], 10, 170, fill=(64, 63, 60, int(200 * alpha)), width=4)
    # rotating swirls
    for k in range(2):
        start = rot + k * 180
        rr = r * (1.25 + 0.12 * k)
        d.arc([cx - rr, cy - rr, cx + rr, cy + rr], start % 360, (start + 80) % 360, fill=ORANGE + (int(235 * alpha),), width=4)
        # dot on arc end
        ang = math.radians((start + 80) % 360)
        ex, ey = cx + math.cos(ang) * rr, cy + math.sin(ang) * rr
        d.ellipse([ex - 7, ey - 7, ex + 7, ey + 7], fill=ORANGE + (int(235 * alpha),))

def draw_balance(canvas, cx, cy, r, tilt, alpha):
    """unstable balance: plank on triangle."""
    d = ImageDraw.Draw(canvas, "RGBA")
    ang = math.radians(tilt)
    # plank
    L = 2 * r
    half = L / 2
    dx, dy = math.cos(ang) * half, math.sin(ang) * half
    y_rot = math.sin(ang) * half
    x1 = cx - dx; y1 = cy - y_rot; x2 = cx + dx; y2 = cy + y_rot
    d.line([(x1, y1), (x2, y2)], fill=(64, 63, 60, int(235 * alpha)), width=8)
    d.ellipse([x1 - 12, y1 - 12, x1 + 12, y1 + 12], fill=(64, 63, 60, int(220 * alpha)))
    d.ellipse([x2 - 12, y2 - 12, x2 + 12, y2 + 12], fill=(64, 63, 60, int(220 * alpha)))
    # triangle fulcrum
    ty = cy + 16
    d.polygon([(cx, ty - 40), (cx - 52, ty + 34), (cx + 52, ty + 34)], outline=(64, 63, 60, int(235 * alpha)), width=4, fill=(255, 255, 255, int(90 * alpha)))
    # wobble dots
    d.ellipse([cx - 70, cy - 88, cx - 60, cy - 78], fill=(214, 90, 52, int(200 * alpha)), outline=(64, 63, 60, int(180 * alpha)), width=2)
    d.ellipse([cx + 58, cy - 95, cx + 69, cy - 84], fill=(214, 90, 52, int(200 * alpha)), outline=(64, 63, 60, int(180 * alpha)), width=2)

def draw_double_vision(canvas, cx, cy, r, t, alpha):
    """blurred double-vision: two offset lenses + streak lines."""
    d = ImageDraw.Draw(canvas, "RGBA")
    wobble = math.sin(t * 2.2) * 7
    # left lens
    d.ellipse([cx - r + wobble, cy - r * 0.8, cx + r * 0.42 + wobble, cy + r * 0.8], outline=(64, 63, 60, int(180 * alpha)), width=4, fill=(255, 255, 255, int(68 * alpha)))
    # eye-ish inner
    d.ellipse([cx - r * 0.36 + wobble, cy - r * 0.28, cx + r * 0.04 + wobble, cy + r * 0.28], outline=(64, 63, 60, int(190 * alpha)), width=3)
    # right lens
    d.ellipse([cx - wobble + r * 0.0, cy - r * 0.8, cx + r * 1.42 - wobble, cy + r * 0.8], outline=(148, 69, 52, int(200 * alpha)), width=4, fill=(232, 150, 88, int(50 * alpha)))
    d.ellipse([cx + r * 0.52 - wobble, cy - r * 0.28, cx + r * 0.94 - wobble, cy + r * 0.28], outline=(148, 69, 52, int(210 * alpha)), width=3)
    # streaks
    for k, off in enumerate([-34, 0, 34]):
        yy = cy + off + math.sin(t * 3.0 + k) * 6
        d.line([(cx - r - 40, yy), (cx + r + 40, yy)], fill=(255, 255, 255, int(120 * alpha)), width=3)

# ---------------------------------------------------------------- scene 5

def render_scene5(t, canvas_w=W, canvas_h=H):
    """t in [0,10)"""
    focus = (0.45, 0.46)
    zoom = 1.10 + 0.30 * smooth(t / 9.6)
    canvas = base_canvas("food", zoom, focus[0], focus[1], cx=W / 2, cy=H * 0.54)

    # fermentation recap flash (global 46.6s ~ local 5.6s)
    if 5.45 < t < 8.65:
        phase = t - 5.45
        max_r = math.hypot(W, H) / 2 + 60
        if phase < 0.55:
            r = 60 + (max_r - 60) * ease_in_out_cubic(phase / 0.55)
        elif phase < 2.55:
            r = max_r
        else:
            r = max_r * (1 - ease_in_out_cubic((phase - 2.55) / 0.55))
        new_img = base_canvas("intestine", 1.35 + 0.10 * math.sin(phase * 2.2), 0.5, 0.5, cx=W / 2, cy=H / 2)
        # morphing particles inside the circle
        for i in range(4):
            fx = W * (0.28 + 0.14 * i)
            fy = H * (0.42 + 0.03 * (i % 2))
            morph = smooth((phase - 0.55 - i * 0.35) / 0.9)
            # hexagon -> microbe
            hexagon(new_img, fx, fy, 16, ORANGE, width=3, alpha=max(0.0, 0.95 * (1 - morph)), fill=(255, 190, 120), fill_alpha=0.5 * max(0.0, 1 - morph))
            microbe(new_img, fx, fy - 20 + morph * 34, 52, 25 + 60 * i, color=ORANGE, alpha=0.95 * morph, scale=0.9)
            # microbe -> molecule
            morph2 = smooth((phase - 1.5 - i * 0.35) / 0.9)
            ethanol_molecule(new_img, fx, fy + 70, 22, 40 + i * 65, color=RED, alpha=0.95 * morph2, scale=0.95)
        new_img = circular_zoom(new_img, canvas, r, cx=W / 2, cy=H * 0.50)
        return new_img

    # title
    if t > 0.5:
        tt = smooth((t - 0.5) / 0.85)
        title = T("حتی بعد از یک وعده غذایی!", size=68, font_path=BOLD, color=(28, 28, 30), max_w=880, shadow=(0, 7, 0.28))[0]
        paste_centered(canvas, title, 190, alpha=tt, scale=0.86 + 0.14 * ease_out_cubic((t - 0.5) / 0.85))
    # secondary
    if t > 2.05:
        tt = smooth((t - 2.05) / 0.7)
        sub = T("غذاهای سرشار از کربوهیدرات", size=37, font_path=REG, color=(72, 70, 64), max_w=780, shadow=(0, 4, 0.26))[0]
        paste_centered(canvas, sub, 330, alpha=tt, scale=0.94 + 0.06 * tt)

    # carbohydrate particles leaving the plate
    if t > 0.8:
        f = (t - 0.8) / 8.6
        for i in range(13):
            xt = W * (0.30 + 0.38 * ((i * 0.618) % 1.0))
            speed = 0.34 + 0.20 * (i % 3)
            yt = H * (0.335 + f * (1.05 + speed * 0.42)) + math.sin(t * 3.1 + i * 1.9) * 18
            ax = W * (0.30 + 0.38 * ((i * 0.618) % 1.0)) + math.sin(t * 2.2 + i) * 30
            a = (1 - f) * 0.95 * (0.55 + 0.45 * math.sin(i * 1.3 + t * 2.0))
            a = max(0.0, min(1.0, a))
            if a > 0.03 and yt < H * 1.05:
                hexagon(canvas, ax, yt, 13 + 5 * (i % 3), ORANGE if i % 2 else RED, width=3, alpha=a, fill=(255, 190, 120), fill_alpha=0.5 * a)

    return canvas

# ---------------------------------------------------------------- scene 6

def render_scene6(t, canvas_w=W, canvas_h=H):
    """t in [0,9)"""
    zoom = 1.02 - 0.20 * smooth((t - 0.2) / 8.4)
    canvas = base_canvas("digestive_clean", zoom, 0.5, 0.55, cx=W / 2, cy=H * 0.42)

    # red highlight fading
    red_a = int(24 * max(0.0, 1 - t / 5.5))
    if red_a > 2:
        ov = Image.new("RGBA", (W, H), (206, 56, 36, red_a))
        canvas = Image.alpha_composite(canvas.convert("RGBA"), ov).convert("RGB")

    # title
    if t > 0.55:
        tt = smooth((t - 0.55) / 1.0)
        title = T("یک اختلال بسیار نادر", size=78, font_path=BOLD, color=(24, 24, 26), max_w=880, shadow=(0, 8, 0.30))[0]
        paste_centered(canvas, title, 205, alpha=tt, scale=0.88 + 0.12 * ease_out_cubic((t - 0.55) / 1.0))

    # subtitle
    if t > 3.9:
        tt = smooth((t - 3.9) / 0.95)
        sub = T("تشخیص تخصصی پزشکی ضروری است", size=44, font_path=REG, color=(48, 47, 44), max_w=840, shadow=(0, 4, 0.26))[0]
        paste_centered(canvas, sub, 335, alpha=tt, scale=0.92 + 0.08 * tt)
        thin_line(canvas, [(W / 2 - 60, 402), (W / 2 + 60, 402)], color=RED, width=3, alpha=0.6 * tt)

    # logo reveal
    if t > 6.55:
        tt = smooth((t - 6.55) / 0.9)
        scale = 0.35 + 0.65 * ease_out_back((t - 6.55) / 0.9)
        icon_size = int(180 * scale)
        logo_img = LOGO.resize((icon_size, icon_size), Image.LANCZOS)
        img = _alpha_img(logo_img, tt)
        canvas.paste(img, (int(W / 2 - icon_size / 2), int(1588 - icon_size / 2)), img)
        word = T("نِمونِت", size=50, font_path=BOLD, color=(34, 33, 30), max_w=600)[0]
        paste_centered(canvas, word, 1745, alpha=tt, scale=0.7 + 0.3 * tt)
        thin_line(canvas, [(W / 2 - 120, 1505), (W / 2 + 120, 1505)], color=(150, 146, 138), width=2, alpha=0.5 * tt)

    return canvas

# ---------------------------------------------------------------- compositor

def black_canvas():
    return Image.new("RGB", (W, H), (13, 12, 11))

def fade_in_from_black(img, a):
    """a in [0,1]: alpha of the image (0 = black)."""
    if a >= 1:
        return img
    black = black_canvas()
    arr_img = np.array(img.convert("RGB")).astype(np.float32)
    arr_blk = np.array(black).astype(np.float32)
    out = arr_blk * (1 - a) + arr_img * a
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))

def crossfade_between(new_img, old_img, a, old_buf_exists):
    """a in [0,1]: 1 = only new."""
    if a >= 1 or not old_buf_exists:
        return new_img
    if a <= 0:
        return old_img
    arr_n = np.array(new_img.convert("RGB")).astype(np.float32)
    arr_o = np.array(old_img.convert("RGB")).astype(np.float32)
    out = arr_o * (1 - a) + arr_n * a
    return Image.fromarray(np.clip(out, 0, 255).astype(np.uint8))

def circular_zoom(new_img, old_img, radius, cx=W / 2, cy=H * 0.36):
    """Old scene revealed outside a circular mask that grows to full screen."""
    canvas = old_img.copy()
    mask = Image.new("L", (W, H), 0)
    d = ImageDraw.Draw(mask)
    d.ellipse([cx - radius, cy - radius, cx + radius, cy + radius], fill=255)
    mask = mask.filter(ImageFilter.GaussianBlur(6))
    out = Image.composite(new_img.convert("RGB"), old_img.convert("RGB"), mask)
    return out

SCENES = [
    (0.0, 8.0, "scene1", render_scene1),
    (8.0, 17.0, "scene2", render_scene2),
    (17.0, 30.0, "scene3", render_scene3),
    (30.0, 41.0, "scene4", render_scene4),
    (41.0, 51.0, "scene5", render_scene5),
    (51.0, 60.0, "scene6", render_scene6),
]

# per-scene transitions
def get_transition(scene_idx, t):
    """return (kind, progress) for current t."""
    start = SCENES[scene_idx][0]
    d = t - start
    if scene_idx == 1 and d < 1.15:
        return ("circle", min(1.0, d / 1.15))
    if scene_idx in (2, 3, 4, 5) and d < 1.05:
        return ("fadefromblack", min(1.0, d / 1.05))
    return (None, None)

def render_frame(idx):
    t = idx / FPS
    # find scene
    scene_idx = 0
    for i, (s, e, name, _) in enumerate(SCENES):
        if t >= s and t < e:
            scene_idx = i
            break
    s, e, name, fn = SCENES[scene_idx]
    t_local = t - s
    canvas = fn(t_local)

    kind, prog = get_transition(scene_idx, t)
    if kind == "circle":
        # render previous scene into old_img
        old_fn = SCENES[scene_idx - 1][3]
        old_img = old_fn(7.3)
        max_r = math.hypot(W, H) / 2 + 40
        radius = 40 + (max_r - 40) * ease_in_out_cubic(prog)
        canvas = circular_zoom(canvas, old_img, radius, cx=W / 2, cy=H * 0.36)
    elif kind == "fadefromblack":
        canvas = fade_in_from_black(canvas, smooth(prog))

    if scene_idx == 0:
        # opening fade from black
        if t < 1.05:
            canvas = fade_in_from_black(canvas, smooth(t / 1.05))
    canvas = apply_vignette_and_grain(canvas, 0.045, 0.42, seed=None)
    return canvas

def e_at(i):
    return SCENES[i][1]

# ---------------------------------------------------------------- main

def main():
    out = "out/video_raw.mp4"
    os.makedirs("out", exist_ok=True)
    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    cmd = [ffmpeg, "-y", "-hide_banner", "-loglevel", "error",
           "-f", "rawvideo", "-pix_fmt", "rgb24",
           "-s", f"{W}x{H}", "-r", str(FPS), "-i", "-",
           "-an", "-c:v", "libx264", "-pix_fmt", "yuv420p",
           "-preset", "medium", "-crf", "18", out]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    t0 = time.time()
    for idx in range(N_FRAMES):
        frame = render_frame(idx)
        proc.stdin.write(frame.tobytes())
        if idx % 60 == 0:
            el = time.time() - t0
            rate = (idx + 1) / el
            print(f"frame {idx+1}/{N_FRAMES}  ({rate:.1f} fps)  elapsed {el:.0f}s", flush=True)
    proc.stdin.close()
    proc.wait()
    print("raw video written:", out)

if __name__ == "__main__":
    main()
