"""Make a test avatar PNG for the browser upload check.

A big, unmistakable face: a warm circle with a letter in it, so it is
obvious in a screenshot whether the custom image is showing or the
drawn portrait is.
"""
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent / "avatar-test.png"
SIZE = 256
COLORS = {
    "C": ((249, 115, 22), (30, 10, 5)),    # orange on dark
    "F": ((16, 185, 129), (3, 20, 16)),    # green on dark
    "E": ((59, 130, 246), (4, 12, 30)),    # blue on dark
}


def make(letter: str, path: Path) -> None:
    fg, bg = COLORS[letter]
    img = Image.new("RGB", (SIZE, SIZE), bg)
    d = ImageDraw.Draw(img)
    d.ellipse((8, 8, SIZE - 8, SIZE - 8), fill=fg)
    try:
        font = ImageFont.truetype("arialbd.ttf", 150)
    except Exception:
        font = ImageFont.load_default()
    bbox = d.textbbox((0, 0), letter, font=font)
    w, h = bbox[2] - bbox[0], bbox[3] - bbox[1]
    d.text(((SIZE - w) / 2 - bbox[0], (SIZE - h) / 2 - bbox[1]), letter,
           fill=bg, font=font)
    img.save(path, "PNG")


if __name__ == "__main__":
    make("C", OUT)
    print("wrote", OUT, OUT.stat().st_size, "bytes")
