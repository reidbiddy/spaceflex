"""Builds spaceflex.ico + spaceflex_icon.png (run once; no runtime dependency).

    python make_icon.py
"""
import math

from PIL import Image, ImageDraw, ImageFilter

OUT_PNG = "spaceflex_icon.png"
OUT_ICO = "spaceflex.ico"
S = 1024          # final size
SS = 4            # supersample factor
W = S * SS

NAVY_TOP, NAVY_BOT = (20, 25, 33), (6, 8, 11)
ORANGE, ORANGE_DK, ORANGE_HI = (255, 122, 26), (196, 72, 8), (255, 173, 74)


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def rounded_mask(size, radius):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return m


def column_gradient(size, stops):
    """stops = [(position 0..1, rgb), ...] -> horizontal gradient image."""
    im = Image.new("RGB", (size, size))
    d = ImageDraw.Draw(im)
    for x in range(size):
        u = x / (size - 1)
        for i in range(len(stops) - 1):
            p0, c0 = stops[i]
            p1, c1 = stops[i + 1]
            if p0 <= u <= p1:
                t = (u - p0) / max(p1 - p0, 1e-6)
                col = lerp(c0, c1, t)
                break
        else:
            col = stops[-1][1]
        d.line([(x, 0), (x, size)], fill=col)
    return im


def rocket_layer(size):
    layer = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    cx = size / 2
    top = size * 0.085
    base = size * 0.795
    h = base - top
    wmax = size * 0.112

    def half_w(t):
        if t < 0.30:
            return wmax * (t / 0.30) ** 0.60
        if t < 0.80:
            return wmax
        return wmax * (1 - 0.44 * ((t - 0.80) / 0.20) ** 1.35)

    right, left = [], []
    steps = 220
    for i in range(steps + 1):
        t = i / steps
        y = top + h * t
        w = half_w(t)
        right.append((cx + w, y))
        left.append((cx - w, y))
    body_poly = right + left[::-1]

    body_mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(body_mask).polygon(body_poly, fill=255)

    grad = column_gradient(size, [
        (0.00, (120, 132, 150)),
        (0.18, (198, 209, 224)),
        (0.42, (248, 251, 255)),
        (0.66, (224, 232, 244)),
        (0.86, (158, 170, 188)),
        (1.00, (108, 118, 136)),
    ])
    body = Image.new("RGB", (size, size))
    body.paste(grad, (0, 0), body_mask)

    # ---- fins
    def fin(side):
        s = 1 if side > 0 else -1
        pts = [
            (cx + s * wmax * 0.94, top + h * 0.615),
            (cx + s * wmax * 1.58, base + h * 0.020),
            (cx + s * wmax * 1.44, base + h * 0.115),
            (cx + s * wmax * 0.58, base + h * 0.010),
        ]
        fmask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(fmask).polygon(pts, fill=255)
        stops = [(0.00, ORANGE_HI), (0.50, ORANGE), (1.00, ORANGE_DK)]
        if side < 0:
            stops = list(reversed(stops))
        fg = column_gradient(size, stops)
        fimg = Image.new("RGB", (size, size))
        fimg.paste(fg, (0, 0), fmask)
        layer.paste(fimg, (0, 0), fmask)

    fin(-1)
    fin(1)

    # ---- body on top of fins
    layer.paste(body, (0, 0), body_mask)
    edge = Image.new("L", (size, size), 0)
    ImageDraw.Draw(edge).line(body_poly + [body_poly[0]], fill=255, width=max(2, int(size * 0.0016)),
                              joint="curve")
    layer.paste(Image.new("RGB", (size, size), (58, 66, 80)), (0, 0), edge)

    # ---- window
    wy = top + h * 0.335
    wr = wmax * 0.46
    d.ellipse([cx - wr * 1.16, wy - wr * 1.16, cx + wr * 1.16, wy + wr * 1.16], fill=(48, 56, 72))
    d.ellipse([cx - wr, wy - wr, cx + wr, wy + wr], fill=(16, 22, 32))
    glass = Image.new("RGB", (size, size))
    gd = ImageDraw.Draw(glass)
    gy0, gy1 = int(wy - wr), int(wy + wr)
    for y in range(gy0, gy1 + 1):
        t = (y - gy0) / max(gy1 - gy0, 1)
        gd.line([(0, y), (size, y)], fill=lerp((126, 178, 208), (14, 30, 46), t ** 1.15))
    gmask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(gmask).ellipse([cx - wr * 0.92, wy - wr * 0.92, cx + wr * 0.92, wy + wr * 0.92], fill=255)
    layer.paste(glass, (0, 0), gmask)
    d.ellipse([cx - wr * 0.56, wy - wr * 0.66, cx - wr * 0.04, wy - wr * 0.16],
              fill=(232, 244, 252, 220))

    # ---- nozzle
    noz = [(cx - wmax * 0.62, base), (cx + wmax * 0.62, base),
           (cx + wmax * 0.44, base + h * 0.055), (cx - wmax * 0.44, base + h * 0.055)]
    d.polygon(noz, fill=(52, 60, 74))
    d.rectangle([cx - wmax * 0.30, base + h * 0.030, cx + wmax * 0.30, base + h * 0.045],
                fill=(28, 34, 44))

    # ---- flame
    def flame(halfw, length, color, blur):
        im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        dd = ImageDraw.Draw(im)
        y0 = base + h * 0.050
        pts = []
        n = 90
        for i in range(n + 1):
            t = i / n
            w = halfw * (1 - t) ** 0.72
            pts.append((cx + w, y0 + length * t))
        for i in range(n, -1, -1):
            t = i / n
            w = halfw * (1 - t) ** 0.72
            pts.append((cx - w, y0 + length * t))
        dd.polygon(pts, fill=color + (255,))
        dd.ellipse([cx - halfw, y0 - halfw * 0.55, cx + halfw, y0 + halfw * 0.55], fill=color + (255,))
        if blur:
            im = im.filter(ImageFilter.GaussianBlur(blur))
        return im

    layer.alpha_composite(flame(wmax * 0.72, h * 0.46, (255, 106, 16), size * 0.010))
    layer.alpha_composite(flame(wmax * 0.46, h * 0.36, (255, 168, 62), size * 0.004))
    layer.alpha_composite(flame(wmax * 0.26, h * 0.26, (255, 246, 216), 0))
    return layer


def build():
    canvas = Image.new("RGB", (W, W), NAVY_BOT)
    d = ImageDraw.Draw(canvas)
    # vertical background gradient
    for y in range(W):
        d.line([(0, y), (W, y)], fill=lerp(NAVY_TOP, NAVY_BOT, (y / W) ** 0.9))

    # warm glow bottom-right
    glow = Image.new("L", (W, W), 0)
    ImageDraw.Draw(glow).ellipse([W * 0.30, W * 0.38, W * 1.18, W * 1.16], fill=150)
    glow = glow.filter(ImageFilter.GaussianBlur(W * 0.14))
    canvas = Image.composite(Image.new("RGB", (W, W), (120, 46, 6)), canvas, glow)

    # subtle inner border
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle([W * 0.012, W * 0.012, W * 0.988, W * 0.988],
                        radius=W * 0.205, outline=(52, 62, 78), width=int(W * 0.006))

    rocket = rocket_layer(W)
    rocket = rocket.rotate(-45, resample=Image.BICUBIC, expand=True)
    target = int(W * 0.70)
    rocket = rocket.resize((target, target), Image.LANCZOS)

    # shadow
    alpha = rocket.getchannel("A").filter(ImageFilter.GaussianBlur(W * 0.012))
    shadow = Image.new("RGBA", rocket.size, (0, 0, 0, 0))
    shadow.putalpha(alpha.point(lambda v: int(v * 0.55)))
    pos = ((W - target) // 2, int(W * 0.095))
    canvas = canvas.convert("RGBA")
    canvas.alpha_composite(shadow, (pos[0] + int(W * 0.008), pos[1] + int(W * 0.012)))
    canvas.alpha_composite(rocket, pos)

    # round the outside
    canvas = canvas.convert("RGB")
    out = Image.new("RGB", (W, W), (10, 12, 15))
    out.paste(canvas, (0, 0), rounded_mask(W, W * 0.205))
    out = out.resize((S, S), Image.LANCZOS)
    out.save(OUT_PNG)
    out.save(OUT_ICO, format="ICO",
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    print("wrote", OUT_PNG, "and", OUT_ICO)


if __name__ == "__main__":
    build()
