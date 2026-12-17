"""Génère les icônes et les écrans de démarrage iOS. Usage : python scripts/make_icons.py (nécessite Pillow)."""
from pathlib import Path

from PIL import Image, ImageDraw

OUT = Path(__file__).parent.parent / "public" / "icons"
BG, INK, GREEN = (8, 7, 7), (246, 241, 235), (185, 236, 217)
NACRE = [(185, 236, 217), (243, 230, 207), (242, 198, 207), (205, 191, 242)]


def mark(size: int, scale: float, bg=BG) -> Image.Image:
    """Un N dont la diagonale est une courbe de cours qui monte."""
    k = 4
    s = size * k
    im = Image.new("RGB" if bg else "RGBA", (s, s), bg or (0, 0, 0, 0))
    d = ImageDraw.Draw(im)
    w, c = s * scale, s / 2
    x0, x1, y0, y1 = c - w / 2, c + w / 2, c - w / 2, c + w / 2
    t = w * 0.17
    white = INK if bg else (255, 255, 255, 255)
    green = GREEN if bg else (255, 255, 255, 255)
    d.rectangle([x0, y0 + w * 0.28, x0 + t, y1], fill=white)
    d.rectangle([x1 - t, y0, x1, y1 - w * 0.28], fill=white)
    pts = [(x0 + t / 2, y1 - t / 2), (x0 + w * 0.36, y0 + w * 0.50), (x0 + w * 0.60, y0 + w * 0.66), (x1 - t / 2, y0 + t / 2)]
    # La courbe est nacrée : un dégradé vu à travers son tracé.
    mask = Image.new("L", (s, s), 0)
    e = ImageDraw.Draw(mask)
    e.line(pts, fill=255, width=int(t), joint="curve")
    for p in pts:
        e.ellipse([p[0] - t / 2, p[1] - t / 2, p[0] + t / 2, p[1] + t / 2], fill=255)
    if bg:
        strip = Image.new("RGB", (4, 1))
        strip.putdata(NACRE)
        ramp = Image.new("RGB", (s, s), NACRE[0])
        ramp.paste(strip.resize((int(w), s), Image.BILINEAR), (int(x0), 0))
        ramp.paste(NACRE[3], (int(x1), 0, s, s))
        im.paste(ramp, (0, 0), mask)
    else:
        im.paste(green, (0, 0), mask)
    return im.resize((size, size), Image.LANCZOS)


OUT.mkdir(parents=True, exist_ok=True)
for n, size, sc in (("icon-192", 192, 0.56), ("icon-512", 512, 0.56), ("maskable-512", 512, 0.44), ("apple-touch-icon", 180, 0.56)):
    mark(size, sc).save(OUT / f"{n}.png")
mark(96, 0.8, None).save(OUT / "badge.png")

# (largeur, hauteur, densité) en points CSS : du SE aux modèles Pro Max récents.
SCREENS = [(375, 667, 2), (414, 896, 2), (375, 812, 3), (390, 844, 3), (393, 852, 3), (402, 874, 3), (414, 896, 3), (420, 912, 3), (428, 926, 3), (430, 932, 3), (440, 956, 3)]
links = []
for w, h, r in SCREENS:
    W, H = w * r, h * r
    im = Image.new("P", (W, H))
    rgb = Image.new("RGB", (W, H), BG)
    m = mark(int(110 * r), 0.8)
    rgb.paste(m, ((W - m.width) // 2, (H - m.height) // 2))
    rgb.quantize(64).save(OUT / f"splash-{W}x{H}.png")
    links.append(f'    <link rel="apple-touch-startup-image" href="/icons/splash-{W}x{H}.png" media="(device-width: {w}px) and (device-height: {h}px) and (-webkit-device-pixel-ratio: {r}) and (orientation: portrait)" />')
print("\n".join(links))
