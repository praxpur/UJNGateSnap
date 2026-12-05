# -*- coding: utf-8 -*-
"""照片序列合成 MP4 视频与文字水印绘制模块。"""
import os

from app.config import APP_NAME_EN, DEFAULT_VIDEO_NAME

_SYSTEM_FONTS = (
    r"C:\Windows\Fonts\msyh.ttc",
    r"C:\Windows\Fonts\simhei.ttf",
    r"C:\Windows\Fonts\simsun.ttc",
    r"C:\Windows\Fonts\arial.ttf",
)


def load_font(size):
    """按优先级加载系统中文字体，失败时回退到默认字体。"""
    from PIL import ImageFont

    for fp in _SYSTEM_FONTS:
        try:
            return ImageFont.truetype(fp, size)
        except Exception:
            continue
    try:
        return ImageFont.load_default(size)
    except Exception:
        return ImageFont.load_default()


def has_video_support():
    """检测当前环境是否具备视频合成所需的可选依赖。"""
    try:
        import imageio.v2  # noqa: F401
        import imageio_ffmpeg  # noqa: F401
        import numpy  # noqa: F401
        from PIL import Image  # noqa: F401
        return True
    except Exception:
        return False


def _draw_fit_text(draw, text, x, y, max_w, size, fill):
    """自动缩小字号使长文本不超过画面宽度，并绘制带描边的文字。"""
    font = load_font(size)
    while size > 8:
        bb = draw.textbbox((0, 0), text, font=font)
        if bb[2] - bb[0] <= max_w:
            break
        size -= 2
        font = load_font(size)
    draw.text(
        (x, y),
        text,
        fill=fill,
        font=font,
        stroke_width=max(1, size // 12),
        stroke_fill=(0, 0, 0),
    )
    return y + size + 10


def make_video(outdir, video_path=None, fps=2, show_name=False, custom_text="", log=print):
    """扫描目录中的所有照片并按文件名（时间顺序）合成为 MP4 视频。"""
    if not has_video_support():
        log("此版本不含视频合成功能, 请使用完整版 %s.exe。" % APP_NAME_EN)
        return False

    import imageio.v2 as imageio
    import numpy as np
    from PIL import Image, ImageDraw

    imgs = []
    for root, _dirs, files in os.walk(outdir):
        for f in files:
            if f.lower().endswith((".jpg", ".jpeg", ".png")):
                imgs.append(os.path.join(root, f))
    imgs.sort()

    if not imgs:
        log("未找到任何图片, 无法合成视频。")
        return False

    if video_path is None:
        video_path = os.path.join(outdir, DEFAULT_VIDEO_NAME + ".mp4")

    log("共 %d 张图片, 开始合成视频(帧率 %s fps)..." % (len(imgs), fps))
    with Image.open(imgs[0]) as first:
        w, h = first.size
    log("统一尺寸为 %dx%d" % (w, h))

    fsize = max(16, w // 16)
    writer = imageio.get_writer(video_path, fps=fps, quality=7)
    try:
        for p in imgs:
            with Image.open(p) as im:
                frame = im.convert("RGB").resize((w, h))
            if show_name or custom_text:
                draw = ImageDraw.Draw(frame)
                y = 12
                if show_name:
                    label = os.path.splitext(os.path.basename(p))[0]
                    y = _draw_fit_text(draw, label, 12, y, w - 24, fsize, (255, 255, 0))
                if custom_text:
                    _draw_fit_text(draw, custom_text, 12, y, w - 24, fsize, (255, 255, 255))
            writer.append_data(np.array(frame))
    finally:
        writer.close()

    log("视频已生成: %s" % video_path)
    return True
