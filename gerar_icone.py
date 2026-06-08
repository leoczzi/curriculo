"""Gera icon.ico e icon.png para o Bot de Currículo."""
from PIL import Image, ImageDraw
import pathlib

BASE_DIR = pathlib.Path(__file__).parent
BLUE_DARK = (18,  58, 130, 255)
WHITE     = (255, 255, 255, 255)
GOLD      = (251, 188,   5, 255)
FOLDER_BG = (210, 228, 255, 255)   # azul claro para linhas de texto


def desenhar(size: int) -> Image.Image:
    s = size
    img = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    d   = ImageDraw.Draw(img)

    # Fundo arredondado
    r = max(4, s // 7)
    d.rounded_rectangle([0, 0, s - 1, s - 1], radius=r, fill=BLUE_DARK)

    # ── Pasta ──────────────────────────────────────────────────────────────
    px1, py1 = s * 2 // 10, s * 28 // 100
    px2, py2 = s * 9 // 10, s * 80 // 100
    pr = max(2, s // 20)
    d.rounded_rectangle([px1, py1, px2, py2], radius=pr, fill=WHITE)

    # Aba superior
    tab_w  = (px2 - px1) * 35 // 100
    tab_h  = max(4, s // 16)
    tab_r  = max(2, s // 22)
    d.rounded_rectangle([px1, py1 - tab_h, px1 + tab_w, py1 + 4],
                        radius=tab_r, fill=WHITE)

    # Linhas de texto dentro da pasta (só em tamanhos grandes o suficiente)
    if s >= 32:
        lx1, lx2 = px1 + s // 12, px2 - s // 12
        for i, frac in enumerate([0.28, 0.43, 0.58]):
            ly = py1 + int((py2 - py1) * frac)
            lw = lx2 if i == 0 else lx1 + (lx2 - lx1) * 7 // 10
            lh = max(2, s // 28)
            d.rounded_rectangle([lx1, ly, lw, ly + lh],
                                 radius=lh // 2, fill=FOLDER_BG)

    # ── Pontos dourados de automação ─────────────────────────────────────
    dot_r = max(2, s // 18)
    dots  = [
        (px1 - dot_r - max(1, s // 28), py1 - dot_r - max(1, s // 28)),  # canto sup-esq
        (px1 + (px2 - px1) // 2, py1 - dot_r * 2 - s // 40),             # centro topo
        (px2 + dot_r // 2 - max(1, s // 28), py1 + (py2 - py1) // 5),    # canto dir
    ]
    for dx, dy in dots:
        d.ellipse([dx - dot_r, dy - dot_r, dx + dot_r, dy + dot_r], fill=GOLD)

    return img


# Gera PNG 512px (aba do navegador / favicon)
img512 = desenhar(512)
img512.save(BASE_DIR / "static" / "icon.png", format="PNG")
print("static/icon.png criado")

# Gera ICO multi-size (atalho do Windows)
imgs = [desenhar(sz) for sz in (16, 32, 48, 256)]
imgs[-1].save(
    BASE_DIR / "static" / "icon.ico",
    format="ICO",
    sizes=[(16, 16), (32, 32), (48, 48), (256, 256)],
    append_images=imgs[:-1],
)
print("static/icon.ico criado")
