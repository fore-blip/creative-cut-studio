"""Frame-addressed FFmpeg render, content-addressed cache and independent media checks."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
import tempfile
from fractions import Fraction
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

FPS = 30
RENDER_FORMAT = "cut-studio-h264-v3"
ACCENT = (239, 85, 202)


def _binary(name):
    override = os.environ.get(name.upper())
    executable = shutil.which(override or name)
    if not executable:
        raise RuntimeError(
            f"找不到 {name}。请安装完整 FFmpeg 并将它加入 PATH，或设置 {name.upper()}。"
        )
    return executable


def _run(args):
    p = subprocess.run([str(arg) for arg in args], capture_output=True, check=False)
    if p.returncode:
        raise RuntimeError(
            p.stderr.decode("utf-8", "replace")[-2400:] or f"command failed: {args[0]}"
        )
    return p.stdout


def _ff(*args):
    return _run(
        [
            _binary("ffmpeg"),
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            *args,
        ]
    )


def _path(root, rel):
    root = Path(root).resolve()
    p = (root / rel).resolve()
    if not p.is_relative_to(root):
        raise ValueError(f"文件超出项目目录：{rel}")
    return p


def _digest(file):
    h = hashlib.sha256()
    with open(file, "rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def _fingerprint(value):
    data = json.dumps(
        value, sort_keys=True, ensure_ascii=False, separators=(",", ":")
    ).encode()
    return hashlib.sha256(data).hexdigest()


def generate_demo_assets(root):
    from .cards import generate

    return generate(root, _binary("ffmpeg"))


def probe(path):
    raw = json.loads(
        _run(
            [
                _binary("ffprobe"),
                "-v",
                "error",
                "-show_streams",
                "-show_format",
                "-of",
                "json",
                path,
            ]
        )
    )
    streams = raw["streams"]
    video = next((s for s in streams if s["codec_type"] == "video"), {})
    fps = Fraction(
        video.get("avg_frame_rate", "0")
        if video.get("avg_frame_rate") not in (None, "0/0")
        else "0"
    )
    duration = float(video.get("duration") or raw["format"].get("duration", 0))
    return {
        "width": int(video.get("width", 0)),
        "height": int(video.get("height", 0)),
        "frames": int(video.get("nb_frames") or round(float(fps) * duration)),
        "fps": float(fps),
        "duration": duration,
        "audio": any(s["codec_type"] == "audio" for s in streams),
    }


def _font_path():
    paths = [
        os.environ.get("STUDIO_CJK_FONT"),
        "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",
        "/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc",
        "/System/Library/Fonts/Hiragino Sans GB.ttc",
        "C:/Windows/Fonts/msyh.ttc",
    ]
    for path in paths:
        if path and Path(path).is_file():
            return Path(path)
    raise RuntimeError(
        "需要中文字体。请安装 Noto Sans CJK，或设置 STUDIO_CJK_FONT 指向支持字幕文字的字体文件。"
    )


def _caption_png(path, text, box, font_file):
    w, h = box[2:]
    if w < 32 or h < 24 or len(text) > 160:
        raise ValueError("字幕框尺寸或字幕长度无效")
    im = Image.new("RGBA", (w, h))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle(
        [0, 0, w - 1, h - 1], radius=min(24, h // 4), fill=(36, 31, 36, 245)
    )
    d.rounded_rectangle([16, h - 11, w - 17, h - 6], radius=2, fill=ACCENT + (255,))
    size = min(64, int(h * 0.53))
    while size >= 12:
        font = ImageFont.truetype(str(font_file), size)
        bbox = d.multiline_textbbox((0, 0), text, font=font, spacing=2, align="center")
        if bbox[2] - bbox[0] < w - 36 and bbox[3] - bbox[1] < h - 22:
            break
        size -= 1
    else:
        raise ValueError("字幕超出可容纳的字数，请缩短文字或扩大字幕框。")
    xy = (
        (w - (bbox[2] - bbox[0])) / 2 - bbox[0],
        (h - 6 - (bbox[3] - bbox[1])) / 2 - bbox[1],
    )
    d.multiline_text(
        xy, text, fill=(252, 249, 241), font=font, spacing=2, align="center"
    )
    im.save(path)


def _clip_cues(clip, cues, variant, w, h):
    result = []
    for cue in cues:
        if "variants" in cue and set(cue["variants"]) != {"A", "B"}:
            raise ValueError("A、B 必须共用相同字幕")
        a = max(clip["start"], cue["start"])
        b = min(clip["end"], cue["end"])
        if a >= b:
            continue
        box = list(cue["box"])
        if len(box) != 4 or any(type(v) is not int for v in box):
            raise ValueError("字幕框使用整数像素坐标")
        x, y, bw, bh = box
        if min(x, y) < 0 or bw <= 0 or bh <= 0 or x + bw > w or y + bh > h:
            raise ValueError("字幕框越出画布")
        result.append(
            {
                "text": cue["text"],
                "box": box,
                "start": a - clip["start"],
                "end": b - clip["start"],
            }
        )
    return result


def _encode_segment(target, src, clip, cues, size, font_file, scratch):
    w, h = size
    a, b = clip["source_in"], clip["source_out"]
    args = ["-threads", "3", "-i", src]
    ops = [f"trim=start_frame={a}:end_frame={b}", "setpts=PTS-STARTPTS"]
    crop = clip.get("crop")
    if crop:
        x, y, cw, ch = crop
        ops.append(f"crop={cw}:{ch}:{x}:{y}")
    ops += [
        f"scale={w}:{h}:force_original_aspect_ratio=decrease",
        f"pad={w}:{h}:(ow-iw)/2:(oh-ih)/2",
        "setsar=1",
    ]
    filters = ["[0:v]" + ",".join(ops) + "[v0]"]
    for idx, cue in enumerate(cues, 1):
        image = scratch / f"{idx}.png"
        _caption_png(image, cue["text"], cue["box"], font_file)
        args += ["-i", image]
        x, y = cue["box"][:2]
        active = f"between(n,{cue['start']},{cue['end'] - 1})"
        filters.append(
            f"[v{idx - 1}][{idx}:v]overlay={x}:{y}:enable='{active}'[v{idx}]"
        )
    _ff(
        *args,
        "-filter_complex_threads",
        "2",
        "-filter_complex",
        ";".join(filters),
        "-map",
        f"[v{len(cues)}]",
        "-an",
        "-t",
        f"{(b - a) / FPS:.9f}",
        "-r",
        str(FPS),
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
        "-bf",
        "0",
        "-video_track_timescale",
        "30000",
        target,
    )


def _join(paths, output, scratch):
    # The manifest contains controlled local names only, even if the project directory contains quotes.
    manifest = scratch / "concat.txt"
    contents = []
    for i, path in enumerate(paths):
        name = f"join-{i}.mp4"
        alias = scratch / name
        alias.unlink(missing_ok=True)
        try:
            os.link(path, alias)
        except OSError:
            shutil.copyfile(path, alias)
        contents.append("file '" + name + "'")
    manifest.write_text("\n".join(contents) + "\n", encoding="utf8")
    _ff(
        "-f",
        "concat",
        "-safe",
        "1",
        "-i",
        manifest,
        "-map",
        "0:v:0",
        "-c",
        "copy",
        "-video_track_timescale",
        "30000",
        "-movflags",
        "+faststart",
        output,
    )


def render(root, timeline, assets, out_dir):
    root, out_dir = Path(root).resolve(), Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    cache = root / "cache" / "segments"
    cache.mkdir(parents=True, exist_ok=True)
    canvas = timeline["canvas"]
    w, h = canvas["width"], canvas["height"]
    if (w, h, canvas["fps"], canvas["frames"]) != (1080, 1920, 30, 450):
        raise ValueError("演示画布需要 1080×1920、30 fps、450 帧")
    font = _font_path()
    font_hash = _digest(font)
    ff_version = _ff("-version").splitlines()[0].decode()
    hits = misses = 0
    segments = {}
    hashes = {}
    paths = {}
    info = {}
    with (
        tempfile.TemporaryDirectory(dir=cache) as ctmp,
        tempfile.TemporaryDirectory(dir=out_dir) as otmp,
    ):
        cs, oscratch = Path(ctmp), Path(otmp)
        for variant in ["A", "B"]:
            segments[variant] = []
            paths[variant] = []
            frame = 0
            for clip in timeline["variants"][variant]:
                asset_id = clip["asset_id"]
                src = _path(root, assets[asset_id]["file"])
                if src not in hashes:
                    hashes[src] = _digest(src)
                    info[src] = probe(src)
                actual = info[src]
                a, b = clip["source_in"], clip["source_out"]
                if actual["fps"] != FPS or a < 0 or b <= a or b > actual["frames"]:
                    raise ValueError(f"{asset_id} 原片帧率或时间范围无效")
                if clip["start"] != frame or clip["end"] - clip["start"] != b - a:
                    raise ValueError("片段轨存在空白、重叠或时长不一致")
                frame = clip["end"]
                crop = clip.get("crop")
                if crop:
                    x, y, cw, ch = crop
                    if (
                        min(x, y) < 0
                        or cw < w
                        or ch < h
                        or x + cw > actual["width"]
                        or y + ch > actual["height"]
                    ):
                        raise ValueError("裁切像素不足或位于原片以外")
                cues = _clip_cues(clip, timeline["subtitles"], variant, w, h)
                key = _fingerprint(
                    [
                        RENDER_FORMAT,
                        ff_version,
                        font_hash,
                        w,
                        h,
                        hashes[src],
                        a,
                        b,
                        crop,
                        cues,
                    ]
                )
                cached = cache / (key + ".mp4")
                reused = cached.is_file()
                if reused:
                    hits += 1
                else:
                    tmp = cs / (key + ".mp4")
                    _encode_segment(tmp, src, clip, cues, (w, h), font, cs)
                    os.replace(tmp, cached)
                    misses += 1
                segments[variant].append(
                    {"id": clip["id"], "fingerprint": key, "cached": reused}
                )
                paths[variant].append(cached)
            if frame != 450:
                raise ValueError("片段未覆盖 450 帧")
        if [s["fingerprint"] for s in segments["A"][1:]] != [
            s["fingerprint"] for s in segments["B"][1:]
        ] or any(timeline["variants"][v][0]["end"] != 90 for v in ["A", "B"]):
            raise ValueError("A/B 仅允许首 90 帧画面不同，主体或字幕不一致")
        body = cs / "body.mp4"
        _join(paths["A"][1:], body, cs)
        shutil.copyfile(body, oscratch / "body.mp4")
        sound = _path(root, timeline["audio"]["file"])
        audio_info = probe(sound)
        if not audio_info["audio"] or audio_info["duration"] < 15:
            raise ValueError("音轨不足 15 秒或文件中没有音频")
        _ff(
            "-i",
            sound,
            "-t",
            "15",
            "-map",
            "0:a:0",
            "-vn",
            "-ar",
            "48000",
            "-c:a",
            "aac",
            "-b:a",
            "128k",
            cs / "score.m4a",
        )
        for variant in ["A", "B"]:
            joined = cs / "joined.mp4"
            _join([paths[variant][0], body], joined, cs)
            _ff(
                "-i",
                joined,
                "-i",
                cs / "score.m4a",
                "-map",
                "0:v:0",
                "-map",
                "1:a:0",
                "-c",
                "copy",
                "-movflags",
                "+faststart",
                oscratch / f"{variant}.mp4",
            )
            extract_frame(oscratch / f"{variant}.mp4", 49, oscratch / f"{variant}.jpg")
        for f in ["A.mp4", "B.mp4", "body.mp4", "A.jpg", "B.jpg"]:
            os.replace(oscratch / f, out_dir / f)
    return {
        "files": {"A": "A.mp4", "B": "B.mp4", "body": "body.mp4"},
        "cache": {"hits": hits, "misses": misses, "segments": segments},
        "audio_source_sha256": _digest(sound),
    }


def extract_frame(mp4, frame, output_image, roi=None, max_width=640):
    """Decode a stated zero-based frame (no approximate seeking), optionally crop first."""
    if type(frame) is not int or frame < 0:
        raise ValueError("抽帧索引必须为非负整数")
    filters = [f"select=eq(n\\,{frame})"]
    if roi is not None:
        x, y, w, h = roi
        if min(x, y) < 0 or min(w, h) <= 0:
            raise ValueError("抽帧区域无效")
        filters.append(f"crop={int(w)}:{int(h)}:{int(x)}:{int(y)}")
    if max_width:
        filters.append(f"scale='min(iw,{int(max_width)})':-2")
    output_image = Path(output_image)
    output_image.parent.mkdir(parents=True, exist_ok=True)
    _ff(
        "-threads",
        "3",
        "-i",
        mp4,
        "-vf",
        ",".join(filters),
        "-frames:v",
        "1",
        "-q:v",
        "2",
        "-update",
        "1",
        output_image,
    )
    if not output_image.is_file():
        raise ValueError(f"找不到视频帧 {frame}")
    return str(output_image)


def inspect_region(mp4, frame, roi, output_image):
    """Test-card-only visual oracle. Count the reserved caption accent in an independently cropped ROI."""
    extract_frame(mp4, frame, output_image, roi=roi, max_width=None)
    with Image.open(output_image) as im:
        pixels = np.asarray(im.convert("RGB"), dtype=np.int16)
    color = np.asarray(ACCENT)
    mask = np.max(np.abs(pixels - color), axis=2) < 60
    fraction = float(mask.mean())
    return {
        "frame": frame,
        "roi": list(roi),
        "caption_fraction": round(fraction, 6),
        "caption_detected": fraction > 0.0025,
        "evidence": str(output_image),
        "method": "decoded-crop-caption-accent",
    }


def _frame_hashes(path):
    raw = _ff(
        "-threads",
        "3",
        "-i",
        path,
        "-map",
        "0:v:0",
        "-an",
        "-pix_fmt",
        "yuv420p",
        "-threads",
        "2",
        "-f",
        "framehash",
        "-hash",
        "sha256",
        "pipe:1",
    )
    return [
        line.rsplit(",", 1)[1].strip()
        for line in raw.decode().splitlines()
        if line and not line.startswith("#")
    ]


def _audio_hash(path):
    pcm = _ff(
        "-i", path, "-vn", "-map", "0:a:0", "-c:a", "pcm_s16le", "-f", "s16le", "pipe:1"
    )
    return hashlib.sha256(pcm).hexdigest()


def inspect_pair(root, out_dir):
    out_dir = Path(out_dir)
    entries = {v: probe(out_dir / f"{v}.mp4") for v in ("A", "B", "body")}
    hashes = {v: _frame_hashes(out_dir / f"{v}.mp4") for v in entries}
    audio = {v: _audio_hash(out_dir / f"{v}.mp4") for v in ("A", "B")}
    identical = audio["A"] == audio["B"]
    count = sum(a != b for a, b in zip(hashes["A"][:90], hashes["B"][:90]))
    body_ok = (
        hashes["A"][90:] == hashes["B"][90:] == hashes["body"]
        and len(hashes["body"]) == 360
    )
    format_ok = all(
        (e["width"], e["height"], e["fps"]) == (1080, 1920, 30)
        for e in entries.values()
    )
    duration_ok = all(
        len(hashes[v]) == 450 and abs(entries[v]["duration"] - 15) < 0.0001
        for v in ("A", "B")
    )
    return {
        "passed": format_ok and duration_ok and body_ok and identical and count > 0,
        "streams": entries,
        "format_ok": format_ok,
        "duration_ok": duration_ok,
        "body_frames": len(hashes["body"]),
        "body_identical": body_ok,
        "changed_opening_frames": count,
        "first_different_body_frame": next(
            (
                90 + i
                for i, (a, b, c) in enumerate(
                    zip(hashes["A"][90:], hashes["B"][90:], hashes["body"])
                )
                if len({a, b, c}) > 1
            ),
            None,
        ),
        "body_framehash_manifest_sha256": _fingerprint(hashes["body"]),
        "audio_identical": identical,
        "decoded_pcm_sha256": audio,
    }


def _sample_rgb(path, frame, crop):
    filters = [f"select=eq(n\\,{int(frame)})"]
    if crop:
        x, y, w, h = map(int, crop)
        filters.append(f"crop={w}:{h}:{x}:{y}")
    filters.append("scale=180:320:flags=area")
    pixels = _ff(
        "-threads",
        "3",
        "-i",
        path,
        "-vf",
        ",".join(filters),
        "-frames:v",
        "1",
        "-an",
        "-threads",
        "1",
        "-pix_fmt",
        "rgb24",
        "-f",
        "rawvideo",
        "pipe:1",
    )
    return np.frombuffer(pixels, dtype=np.uint8).reshape((320, 180, 3))


def compare_frame(
    source, source_frame, crop, rendered, output_frame, caption_box, action_roi=None
):
    """Check decoded pixels against a trusted source timecode; mask the caption before comparing.

    The match is sampled at 180x320. A matching sample binds the output to the logged source;
    semantic action and SKU labels still come from trusted records or a separate visual review.
    All boxes except the source crop use 1080x1920 output coordinates.
    """
    ref = _sample_rgb(source, source_frame, crop)
    actual = _sample_rgb(rendered, output_frame, None)
    delta = np.abs(ref.astype(np.int16) - actual.astype(np.int16)).mean(axis=2)
    keep = np.ones(delta.shape, dtype=bool)

    def area(box, margin=0):
        x, y, w, h = box
        return (
            slice(max(0, y // 6 - margin), min(320, (y + h + 5) // 6 + margin)),
            slice(max(0, x // 6 - margin), min(180, (x + w + 5) // 6 + margin)),
        )

    if caption_box:
        keep[area(caption_box, 1)] = False
    if not keep.any():
        raise ValueError("字幕完全覆盖抽查画面")
    scene_mae = float(delta[keep].mean())
    action_mae = None
    if action_roi:
        region = area(action_roi)
        mask = keep[region]
        if mask.any():
            action_mae = float(delta[region][mask].mean())
    return {
        "output_frame": output_frame,
        "source_frame": source_frame,
        "reference_mae_255": round(scene_mae, 3),
        "action_region_mae_255": round(action_mae, 3)
        if action_mae is not None
        else None,
        "matched": scene_mae < 3 and (action_mae is None or action_mae < 7),
        "method": "decoded-source/output area-resample 180x320, subtitle masked",
    }
