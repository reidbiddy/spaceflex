"""Builds spaceflex.ico + spaceflex_icon.png (run once; no runtime dependency).

    python make_icon.py

The mark is the in-app one: a bold ember F on a near-black tile with a faint warm
bloom. The filenames stay SpaceFlex because the spec, release script and updater all
still point at them.
"""
from PIL import Image, ImageDraw, ImageFilter

OUT_PNG = "spaceflex_icon.png"
OUT_ICO = "spaceflex.ico"
S = 1024          # final size
SS = 2            # supersample factor
W = S * SS

CHAR_TOP, CHAR_BOT = (23, 27, 34), (6, 7, 9)
EDGE = (52, 58, 68)
EMBER_HI, EMBER, EMBER_DK = (255, 186, 138), (255, 106, 43), (176, 54, 8)


def lerp(a, b, t):
    return tuple(int(round(a[i] + (b[i] - a[i]) * t)) for i in range(3))


def vertical_gradient(size, stops):
    """stops = [(position 0..1, rgb), ...] -> a top-to-bottom gradient image."""
    im = Image.new("RGB", (size, size))
    d = ImageDraw.Draw(im)
    for y in range(size):
        u = y / (size - 1)
        for i in range(len(stops) - 1):
            p0, c0 = stops[i]
            p1, c1 = stops[i + 1]
            if p0 <= u <= p1:
                t = (u - p0) / max(p1 - p0, 1e-6)
                col = lerp(c0, c1, t)
                break
        else:
            col = stops[-1][1]
        d.line([(0, y), (size, y)], fill=col)
    return im


def rounded_mask(size, radius):
    m = Image.new("L", (size, size), 0)
    ImageDraw.Draw(m).rounded_rectangle([0, 0, size - 1, size - 1], radius=radius, fill=255)
    return m


def f_mask(size, compact=False):
    """A bold F: one stem, a full top arm and a shorter middle arm."""
    m = Image.new("L", (size, size), 0)
    d = ImageDraw.Draw(m)
    if compact:
        x0, y0 = size * 0.30, size * 0.25
        stem, top_arm, mid_arm, height = size * 0.15, size * 0.41, size * 0.31, size * 0.50
    else:
        x0, y0 = size * 0.325, size * 0.265
        stem, top_arm, mid_arm, height = size * 0.125, size * 0.36, size * 0.265, size * 0.47
    rad = stem * 0.30
    mid_y = y0 + height * 0.42
    d.rounded_rectangle([x0, y0, x0 + stem, y0 + height], radius=rad, fill=255)
    d.rounded_rectangle([x0, y0, x0 + top_arm, y0 + stem], radius=rad, fill=255)
    d.rounded_rectangle([x0, mid_y, x0 + mid_arm, mid_y + stem], radius=rad, fill=255)
    return m


def compact(size):
    """A 16/24px frame: heavier F, no bloom or soft shadow.

    The full mark's bloom and drop shadow turn into haze once the tile is only a few
    pixels wide, so the small frames keep a bolder F on the same tile.
    """
    ss = 8
    w = size * ss
    canvas = vertical_gradient(w, [(0.00, CHAR_TOP), (0.55, (11, 13, 17)), (1.00, CHAR_BOT)])
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle([w * 0.018, w * 0.018, w * 0.982, w * 0.982],
                        radius=w * 0.205, outline=EDGE, width=max(2, int(w * 0.006)))
    mask = f_mask(w, compact=True)
    ember = vertical_gradient(w, [(0.00, EMBER_HI), (0.30, EMBER),
                                  (0.72, (238, 82, 22)), (1.00, EMBER_DK)])
    mark = Image.new("RGB", (w, w), (0, 0, 0))
    mark.paste(ember, (0, 0), mask)
    canvas.paste(mark, (0, 0), mask)
    out = Image.new("RGB", (w, w), (7, 8, 10))
    out.paste(canvas, (0, 0), rounded_mask(w, w * 0.22))
    return out.resize((size, size), Image.LANCZOS)


def build():
    canvas = vertical_gradient(W, [(0.00, CHAR_TOP), (0.55, (11, 13, 17)), (1.00, CHAR_BOT)])

    # warm bloom behind the mark, low and slightly right
    glow = Image.new("L", (W, W), 0)
    ImageDraw.Draw(glow).ellipse([W * 0.12, W * 0.34, W * 1.02, W * 1.20], fill=120)
    glow = glow.filter(ImageFilter.GaussianBlur(W * 0.16))
    canvas = Image.composite(Image.new("RGB", (W, W), (82, 27, 6)), canvas, glow)

    # hairline inner border
    d = ImageDraw.Draw(canvas)
    d.rounded_rectangle([W * 0.018, W * 0.018, W * 0.982, W * 0.982],
                        radius=W * 0.205, outline=EDGE, width=max(2, int(W * 0.004)))

    mask = f_mask(W)

    ember = vertical_gradient(W, [(0.00, EMBER_HI), (0.28, EMBER),
                                  (0.72, (238, 82, 22)), (1.00, EMBER_DK)])
    mark = Image.new("RGB", (W, W), (0, 0, 0))
    mark.paste(ember, (0, 0), mask)

    # a soft drop shadow lifts the mark off the tile
    shadow = Image.new("L", (W, W), 0)
    shadow.paste(mask, (0, 0))
    shadow = shadow.filter(ImageFilter.GaussianBlur(W * 0.012))
    shade = Image.new("RGB", (W, W), (0, 0, 0))
    canvas = canvas.convert("RGBA")
    canvas.paste(shade, (int(W * 0.006), int(W * 0.010)), shadow.point(lambda v: int(v * 0.55)))
    canvas = canvas.convert("RGB")
    canvas.paste(mark, (0, 0), mask)

    # round the outside and trim to the final size
    out = Image.new("RGB", (W, W), (7, 8, 10))
    out.paste(canvas, (0, 0), rounded_mask(W, W * 0.22))
    out = out.resize((S, S), Image.LANCZOS)
    out.save(OUT_PNG)
    out.save(OUT_ICO, format="ICO",
             sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)],
             append_images=[compact(16), compact(24)])
    print("wrote", OUT_PNG, "and", OUT_ICO)


if __name__ == "__main__":
    build()
