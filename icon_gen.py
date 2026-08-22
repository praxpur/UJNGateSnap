# -*- coding: utf-8 -*-
from PIL import Image, ImageDraw

S = 256
SC = 4
W = S * SC


def scale(v):
    return int(v * SC)


def gradient(size, top, bottom):
    col = Image.new("RGB", (1, size))
    for y in range(size):
        t = y / (size - 1)
        col.putpixel((0, y), tuple(int(top[i] + (bottom[i] - top[i]) * t) for i in range(3)))
    return col.resize((size, size))


top = (96, 156, 241)
bottom = (46, 91, 216)

bg = gradient(W, top, bottom)

mask = Image.new("L", (W, W), 0)
md = ImageDraw.Draw(mask)
md.rounded_rectangle([0, 0, W, W], radius=scale(56), fill=255)

icon = Image.new("RGBA", (W, W), (0, 0, 0, 0))
icon.paste(bg, (0, 0), mask)

d = ImageDraw.Draw(icon)
white = (255, 255, 255, 255)
lens_dark = (46, 91, 216, 255)
lens_light = (130, 178, 255, 255)

d.rounded_rectangle([scale(36), scale(100), scale(220), scale(176)], radius=scale(16), fill=white)
d.rounded_rectangle([scale(92), scale(70), scale(164), scale(104)], radius=scale(10), fill=white)

cx, cy = scale(128), scale(138)
d.ellipse([cx - scale(30), cy - scale(30), cx + scale(30), cy + scale(30)], fill=lens_dark)
d.ellipse([cx - scale(21), cy - scale(21), cx + scale(21), cy + scale(21)], fill=lens_light)
d.ellipse([cx - scale(9), cy - scale(11), cx + scale(5), cy + scale(3)], fill=white)

icon = icon.resize((S, S), Image.LANCZOS)
icon.save("icon.png")
icon.save("icon.ico", format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print("icon.png / icon.ico generated")
