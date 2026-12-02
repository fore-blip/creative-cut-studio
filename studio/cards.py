"""Create original, deterministic moving product test cards. Coordinates use a 1080-wide stage."""

from __future__ import annotations

import math
import os
import subprocess
import tempfile
import wave
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

SPECS = {
    "STD-WIDE": (1620, 2880, 240),
    "STD-BAG": (1080, 1920, 150),
    "STD-END": (1080, 1920, 90),
    "PRO-MACRO": (1080, 1920, 90),
}


def _smooth(t):
    t = max(0.0, min(1.0, t))
    return t * t * (3 - 2 * t)


class Stage:
    def __init__(self, image, view=(1, 0, 0)):
        self.draw = ImageDraw.Draw(image)
        self.scale = image.width / 1080
        self.zoom, self.cx, self.cy = view

    def point(self, xy):
        x, y = xy
        return (
            round((x * self.zoom + self.cx) * self.scale),
            round((y * self.zoom + self.cy) * self.scale),
        )

    def poly(self, pts, color):
        self.draw.polygon([self.point(p) for p in pts], color)

    def line(self, pts, color, w=2):
        self.draw.line(
            [self.point(p) for p in pts],
            color,
            width=max(1, round(w * self.scale * self.zoom)),
            joint="curve",
        )

    def ellipse(self, xy, radius, color):
        x, y = xy
        rx, ry = radius
        self.draw.ellipse(
            [self.point((x - rx, y - ry)), self.point((x + rx, y + ry))], color
        )


def _background(width, height, kind):
    # Studio wall and desk, with soft directional light and a window-frame shadow.
    y, x = np.ogrid[0:640, 0:360]
    u, v = x / 360.0, y / 640.0
    desk = v > 0.355 + u * 0.017
    if kind == "PRO-MACRO":
        wall, table = (135, 152, 164), (145, 162, 168)
    elif kind == "STD-BAG":
        wall, table = (195, 169, 141), (215, 181, 144)
    elif kind == "STD-END":
        wall, table = (187, 166, 137), (223, 197, 160)
    else:
        wall, table = (195, 165, 133), (225, 193, 155)
    grad = 16 * (1 - u) + 8 * (1 - v) - 14 * (u - 0.3) ** 2
    slant = u + 0.58 * v
    shade = 29 * np.clip((slant - 0.71) / 0.06, 0, 1) - 16 * np.clip(
        (slant - 0.91) / 0.065, 0, 1
    )
    shade += 12 * np.exp(-(((slant - 0.48) / 0.020) ** 2))
    noise = np.random.default_rng(318).normal(0, 0.55, (640, 360))
    pixels = np.stack(
        [np.where(desk, t, w) + grad - shade + noise for t, w in zip(table, wall)],
        axis=-1,
    )
    bg = Image.fromarray(np.uint8(np.clip(pixels, 0, 255))).resize(
        (width, height), Image.Resampling.BICUBIC
    )
    # A feathered contact shadow grounds the product. It remains separate from the moving geometry.
    mask = Image.new("L", (width, height))
    m = Stage(mask)
    if kind == "STD-BAG":
        m.poly([(183, 1110), (690, 992), (1050, 1310), (585, 1460), (279, 1260)], 97)
    else:
        m.poly([(149, 1035), (465, 925), (779, 963), (961, 1106), (501, 1161)], 89)
    mask = mask.filter(ImageFilter.GaussianBlur(radius=int(26 * width / 1080)))
    return Image.composite(Image.new("RGB", bg.size, (97, 75, 55)), bg, mask)


def _plate(stage, start, end, depth, thickness, colors, slots=False):
    """Beveled aluminum slab projected in profile with an extruded back edge."""
    x, y = start
    xx, yy = end
    dx, dy = depth
    t = thickness
    corners = [(x, y), (xx, yy), (xx + dx, yy + dy), (x + dx, y + dy)]
    stage.poly([(x, y), (xx, yy), (xx, yy + t), (x, y + t)], colors[1])
    stage.poly(
        [(xx, yy), (xx + dx, yy + dy), (xx + dx, yy + dy + t), (xx, yy + t)], colors[2]
    )
    stage.poly(corners, colors[0])
    stage.line(corners + [corners[0]], colors[3], 1.8)
    stage.line([(x, y + 1), (xx, yy + 1)], colors[3], 2)
    if slots:
        # Recesses follow the panel's perspective at every angle.
        for f0, f1 in ((0.22, 0.41), (0.49, 0.68)):

            def uv(a, b):
                return x + (xx - x) * a + dx * b, y + (yy - y) * a + dy * b

            p = [uv(f0, 0.29), uv(f1, 0.29), uv(f1, 0.68), uv(f0, 0.68)]
            stage.poly(p, colors[1])
            stage.line([p[3], p[2], p[1]], colors[2], 3)


def _arm(stage, p, q, width, fill, highlight):
    x, y = p
    xx, yy = q
    l = math.hypot(xx - x, yy - y)
    vx, vy = -(yy - y) * width / (2 * l), (xx - x) * width / (2 * l)
    stage.poly(
        [(x + vx, y + vy), (xx + vx, yy + vy), (xx - vx, yy - vy), (x - vx, y - vy)],
        fill,
    )
    for endpoint in (p, q):
        stage.ellipse(endpoint, (width / 2, width / 2), fill)
    stage.line([(x + vx, y + vy), (xx + vx, yy + vy)], highlight, 2.3)


def _pivot(stage, center, radius, dark):
    x, y = center
    for r, c in [
        (radius + 2, "#474845"),
        (radius, "#727772"),
        (radius * 0.8, "#cad0c8"),
        (radius * 0.64, "#90938b"),
        (radius * 0.36, dark),
    ]:
        stage.ellipse((x, y), (r, r * 0.93), c)
    stage.line([(x - 5, y - 2), (x + 5, y + 2)], "#363a39", 2)


def _stand(stage, folded, pro=False):
    # The lower hinge stays at (540, 1000). Both A and the cropped B use this same physical point.
    k = folded
    palette = (
        ("#384751", "#19252a", "#172026", "#61737c")
        if pro
        else ("#c9c9bc", "#777d77", "#525952", "#f0eadd")
    )
    front = (540, 1000)
    depth = (134, -88)
    ax, ay = front
    # Rising link retreats toward the back of the base as the product folds.
    angle = math.radians(13 + 55 * (1 - k))
    upper = (ax - 288 * math.cos(angle), ay - 288 * math.sin(angle))
    _plate(stage, (181, 1017), (705, 1017), depth, 17, palette, True)
    for d, color in ((depth, "#777f78"), ((0, 0), palette[1])):
        a, b = (ax + d[0], ay + d[1]), (upper[0] + d[0], upper[1] + d[1])
        _arm(stage, a, b, 39, color, palette[3])
        _pivot(stage, a, 18, "#686c67")
    tilt = math.radians(3 + 20 * (1 - k))
    ux, uy = upper
    u = (math.cos(tilt), math.sin(tilt))
    left = (ux - 146 * u[0], uy - 146 * u[1] - 10)
    right = (ux + 306 * u[0], uy + 306 * u[1] - 10)
    _plate(stage, left, right, depth, 15, palette, True)
    # Two raised stops retain the laptop on the inclined top panel.
    for b in (0.06, 0.79):
        rx, ry = right[0] + b * depth[0], right[1] + b * depth[1]
        stage.poly(
            [(rx - 10, ry), (rx, ry), (rx + 4, ry - 24), (rx - 5, ry - 24)], palette[1]
        )
        stage.line([(rx - 5, ry - 24), (rx + 4, ry - 24)], palette[3], 3)
    _pivot(stage, upper, 15, "#62655f")
    _pivot(stage, front, 22, "#5b605b")


def _bag(stage, progress):
    # An open zip pocket is drawn as separate back and front surfaces; insertion is occluded.
    bag_back = [
        (132, 930),
        (630, 762),
        (922, 1015),
        (854, 1270),
        (389, 1425),
        (112, 1130),
    ]
    stage.poly(bag_back, "#4b5345")
    stage.line([(164, 921), (237, 811), (382, 751), (498, 821)], "#465143", 26)
    stage.line([(164, 917), (239, 812), (383, 753), (495, 820)], "#75816a", 10)
    rim = [(161, 981), (665, 814), (862, 981), (360, 1163)]
    stage.poly(rim, "#263229")
    stage.line([rim[0], rim[1], rim[2]], "#91957b", 8)
    # A small silver folded stand moves diagonally into the open pouch.
    t = _smooth(progress)
    x, y = 254 + 154 * t, 704 + 370 * t
    top = [(x, y), (x + 363, y - 118), (x + 472, y - 25), (x + 106, y + 104)]
    for ofs, color in ((22, "#626c62"), (12, "#aab1a7"), (0, "#dfe0d0")):
        stage.poly([(a, b + ofs) for a, b in top], color)
    stage.line([top[1], top[2], top[3]], "#f1eadb", 4)
    for j in (0, 1):
        a = x + 87 + j * 110
        b = y - 9 - j * 36
        stage.poly(
            [(a, b), (a + 73, b - 25), (a + 100, b - 3), (a + 26, b + 22)], "#777f71"
        )
    stage.ellipse((x + 91, y + 92), (14, 9), "#5b635b")
    front = [
        (111, 1069),
        (359, 1149),
        (865, 971),
        (922, 1018),
        (853, 1281),
        (389, 1440),
        (108, 1138),
    ]
    stage.poly(front, "#647359")
    stage.poly([(111, 1069), (359, 1149), (389, 1440), (108, 1138)], "#58684e")
    stage.line([(365, 1166), (864, 993), (900, 1019)], "#9caa8e", 5)
    for i in range(43):
        f = i / 42
        xx, yy = 370 + 483 * f, 1156 - 165 * f
        stage.line([(xx, yy), (xx + 3, yy + 5)], "#b8b8a1", 2)
    stage.line([(443, 1290), (785, 1173)], "#424f3e", 10)
    stage.line([(447, 1286), (786, 1169)], "#839279", 3)
    stage.line([(735, 1186), (744, 1220)], "#c6bc98", 10)


def write_clip(target: Path, asset_id: str, ffmpeg: str):
    width, height, frames = SPECS[asset_id]
    background = _background(width, height, asset_id)
    cmd = [
        ffmpeg,
        "-v",
        "error",
        "-y",
        "-f",
        "rawvideo",
        "-pix_fmt",
        "rgb24",
        "-s",
        f"{width}x{height}",
        "-r",
        "30",
        "-i",
        "pipe:0",
        "-an",
        "-c:v",
        "libx264",
        "-threads",
        "3",
        "-preset",
        "veryfast",
        "-crf",
        "17",
        "-pix_fmt",
        "yuv420p",
        "-g",
        "30",
        "-movflags",
        "+faststart",
        str(target),
    ]
    with subprocess.Popen(cmd, stdin=subprocess.PIPE) as proc:
        try:
            for frame in range(frames):
                im = background.copy()
                if asset_id == "STD-BAG":
                    _bag(Stage(im), (frame - 12) / 115)
                elif asset_id == "STD-END":
                    _stand(Stage(im, (1.02, -8, -3)), 1.0)
                elif asset_id == "PRO-MACRO":
                    _stand(Stage(im, (1.75, -425, -731)), _smooth(frame / 89), True)
                else:
                    # First fold (30..119), then a second take with a brief opening before folding.
                    if frame < 120:
                        fold = _smooth((frame - 30) / 87)
                    elif frame < 137:
                        fold = 1 - _smooth((frame - 120) / 16)
                    else:
                        fold = _smooth((frame - 141) / 89)
                    _stand(Stage(im), fold)
                proc.stdin.write(im.tobytes())
        finally:
            proc.stdin.close()
        if proc.wait():
            raise RuntimeError(f"FFmpeg failed while generating {asset_id}")


def write_score(path: Path):
    sr = 48000
    t = np.arange(15 * sr) / sr
    mix = np.zeros_like(t)
    # Original plucked, mellow five-note score. Identical PCM is used for both edits.
    for j, midi in enumerate(
        [50, 57, 62, 64, 57, 52, 59, 64, 66, 59, 55, 62, 67, 69, 62, 50, 57, 62, 64, 57]
    ):
        d = t - (0.16 + 0.70 * j)
        active = d >= 0
        f = 440 * 2 ** ((midi - 69) / 12)
        tt = d[active]
        mix[active] += (
            0.14
            * (1 - np.exp(-tt * 45))
            * np.exp(-tt * 2.3)
            * (np.sin(2 * np.pi * f * tt) + 0.23 * np.sin(4 * np.pi * f * tt))
        )
    mix *= np.minimum(1, np.maximum(0, (15 - t) * 2))
    with wave.open(str(path), "wb") as out:
        out.setparams((1, 2, sr, 0, "NONE", "not compressed"))
        out.writeframes((mix * 32767).astype("<i2").tobytes())


def generate(root, ffmpeg):
    directory = Path(root) / "assets"
    directory.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=directory) as td:
        for asset_id in SPECS:
            path = directory / f"{asset_id}.mp4"
            if not path.exists():
                tmp = Path(td) / path.name
                write_clip(tmp, asset_id, ffmpeg)
                os.replace(tmp, path)
        path = directory / "score.wav"
        if not path.exists():
            tmp = Path(td) / path.name
            write_score(tmp)
            os.replace(tmp, path)
    return {
        k: {"file": f"assets/{k}.mp4", "width": w, "height": h, "frames": n, "fps": 30}
        for k, (w, h, n) in SPECS.items()
    }
