# -*- coding: utf-8 -*-
from PIL import Image, ImageDraw

S = 256
SC = 4
W = S * SC


def sc(v):
    return int(v * SC)


BG = (47, 111, 235, 255)        # MD3 主色蓝
WHITE = (255, 255, 255, 255)
SHUTTER = (31, 82, 179, 255)    # 快门内圈(比背景略深)

icon = Image.new("RGBA", (W, W), (0, 0, 0, 0))
d = ImageDraw.Draw(icon)

# 圆角方形背景
d.rounded_rectangle([0, 0, W, W], radius=sc(58), fill=BG)

# 房子屋顶(三角形)
d.polygon([(sc(128), sc(56)), (sc(46), sc(134)), (sc(210), sc(134))], fill=WHITE)

# 房子主体(圆角矩形)
d.rounded_rectangle([sc(74), sc(122), sc(182), sc(194)], radius=sc(10), fill=WHITE)

# 相机快门(圆形挖孔 + 中心圆)
d.ellipse([sc(128 - 27), sc(158 - 27), sc(128 + 27), sc(158 + 27)], fill=SHUTTER)
d.ellipse([sc(128 - 10), sc(158 - 10), sc(128 + 10), sc(158 + 10)], fill=WHITE)

icon = icon.resize((S, S), Image.LANCZOS)
icon.save("icon.png")
icon.save("icon.ico", format="ICO", sizes=[(256, 256), (128, 128), (64, 64), (48, 48), (32, 32), (16, 16)])
print("icon.png / icon.ico generated")
