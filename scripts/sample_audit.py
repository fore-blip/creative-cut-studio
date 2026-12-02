"""Reproduce the 48 decoded-source samples using the shipped two-revision snapshot."""

import argparse
import json
import sys
import tempfile
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio.media import compare_frame, inspect_region, probe
from studio.planning import output_roi
from studio.workflow import checksum


def audit_revision(revision, assets, scratch):
    timeline = json.loads((revision / "timeline.json").read_text())
    samples = []
    for version, clips in timeline["variants"].items():
        movie = revision / f"{version}.mp4"
        for clip, subtitle in zip(clips, timeline["subtitles"]):
            asset = assets[clip["asset_id"]]
            roi = output_roi(asset, clip)
            for frame in (
                clip["start"] + 1,
                (clip["start"] + clip["end"]) // 2,
                clip["end"] - 2,
            ):
                source_frame = clip["source_in"] + frame - clip["start"]
                sample = compare_frame(
                    ROOT / asset["file"],
                    source_frame,
                    clip["crop"],
                    movie,
                    frame,
                    subtitle["box"],
                    roi,
                )
                region = inspect_region(movie, frame, roi, scratch / "crop.jpg")
                samples.append(
                    dict(
                        version=version,
                        asset=clip["asset_id"],
                        **sample,
                        caption_in_roi=region["caption_detected"],
                        accent_fraction=region["caption_fraction"],
                    )
                )
    return {
        "revision": revision.name,
        "A_sha256": checksum(revision / "A.mp4"),
        "B_sha256": checksum(revision / "B.mp4"),
        "samples": samples,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    manifest = json.loads((ROOT / "examples/demo-pack.json").read_text())
    assets = {
        asset["id"]: dict(asset, **probe(ROOT / asset["file"]))
        for asset in manifest["assets"]
    }
    with tempfile.TemporaryDirectory() as temp:
        scratch = Path(temp)
        with zipfile.ZipFile(ROOT / "delivery/workspace.zip") as archive:
            for name in archive.namelist():
                if not (scratch / name).resolve().is_relative_to(scratch.resolve()):
                    raise ValueError("快照路径越界")
            archive.extractall(scratch)
        rows = [
            audit_revision(t.parent, assets, scratch)
            for t in sorted(scratch.glob("workspace/*/r*/timeline.json"))
        ]
    report = {
        "method": "从每个镜头首、中、末选三帧，独立缩放原片与成片至 180x320，屏蔽字幕后比较 RGB。同时按授权动作 ROI 检查成片字幕专用色。",
        "scope": "原创程序测试卡；动作名称与 SKU 来自制作记录和商品卡；色差验证像素相符。",
        "revisions": rows,
    }
    if args.report:
        args.report.write_text(
            json.dumps(report, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
        )
    assert len(rows) == 2 and all(
        len(row["samples"]) == 24 and all(s["matched"] for s in row["samples"])
        for row in rows
    )
    assert any(s["caption_in_roi"] for s in rows[0]["samples"])
    assert not any(s["caption_in_roi"] for s in rows[1]["samples"])
    print("48 帧已匹配到所引原片。首版检出遮挡，修订版 24 个抽样位置全部通过。")


if __name__ == "__main__":
    main()
