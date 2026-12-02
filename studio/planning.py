"""Frame-addressed evidence, candidate search and timeline constraints."""

from __future__ import annotations

import copy
import datetime as dt

CANVAS = {"width": 1080, "height": 1920, "fps": 30, "frames": 450}
SHARED = [
    {"track": "video", "start": 90, "end": 450},
    {"track": "subtitles", "start": 0, "end": 450},
    {"track": "audio", "start": 0, "end": 450},
]
SLOTS = (("open", 0, 90), ("fold", 90, 210), ("bag", 210, 360), ("end", 360, 450))
DEFAULT_BOX = [170, 1500, 740, 145]


def day(s):
    return dt.date.fromisoformat(s)


def rights(record, brief):
    if record.get("withdrawn"):
        return "素材已撤回"
    if record.get("unavailable"):
        return record["unavailable"]
    if not record.get("rights_evidence") or not {"edit", "export"} <= set(
        record.get("uses", [])
    ):
        return "缺少剪辑或分发授权及其依据"
    try:
        if not day(brief["valid_from"]) <= dt.date.today() <= day(brief["valid_to"]):
            return "活动当前未生效或已过期"
        if day(record["valid_from"]) > day(brief["valid_from"]) or day(
            record["valid_to"]
        ) < day(brief["valid_to"]):
            return "素材授权未覆盖完整活动有效期"
    except (KeyError, ValueError, TypeError):
        return "授权或活动有效期无效"
    return ""


def rect(value, w, h):
    return (
        isinstance(value, (list, tuple))
        and len(value) == 4
        and all(type(n) is int for n in value)
        and value[0] >= 0
        and value[1] >= 0
        and value[2] > 0
        and value[3] > 0
        and value[0] + value[2] <= w
        and value[1] + value[3] <= h
    )


def inside(inner, outer):
    x, y, w, h = inner
    a, b, c, d = outer
    return x >= a and y >= b and x + w <= a + c and y + h <= b + d


def intersects(a, b):
    return max(a[0], b[0]) < min(a[0] + a[2], b[0] + b[2]) and max(a[1], b[1]) < min(
        a[1] + a[3], b[1] + b[3]
    )


def source_problem(asset, brief):
    if asset.get("sku") != brief["sku"] or not asset.get("sku_evidence"):
        return f"型号冲突或无型号凭据：活动 {brief['sku']}，素材 {asset.get('sku', '未知')}。{asset.get('sku_evidence', '')}"
    return rights(asset, brief)


def shot_problem(asset, shot, start, end, crop=None):
    if not 0 <= shot["start"] <= start < end <= shot["end"] <= asset["frames"]:
        return "所选时间段超出经确认的动作时间码"
    if not shot.get("action") or shot.get("visible") is False:
        return "动作在指定时间段缺少可见证据"
    if not rect(shot.get("roi"), asset["width"], asset["height"]):
        return "缺少可独立检查的动作区域或坐标越界"
    if crop is None:
        if asset["width"] * 16 != asset["height"] * 9:
            return "非 9:16 原片需要明确的授权裁切区域"
        if asset["width"] < 1080 or asset["height"] < 1920:
            return "原片像素不足"
    else:
        if "crop" not in asset["uses"]:
            return "未获裁切授权"
        if not rect(crop, asset["width"], asset["height"]) or any(n % 2 for n in crop):
            return "裁切越界或含奇数像素"
        if crop[2] < 1080 or crop[3] < 1920 or crop[2] * 16 != crop[3] * 9:
            return "裁切后像素不足或画幅不符"
        if not inside(shot["roi"], crop):
            return "裁切将动作区域截断"
        limits = [
            box
            for box in (shot.get("crop"), shot.get("framing_crop"))
            if rect(box, asset["width"], asset["height"])
        ]
        if not any(inside(crop, box) for box in limits):
            return "裁切坐标超出已确认的原片区域"
    return ""


def candidates(pack):
    brief = pack["brief"]
    matches = {}
    excluded = []
    for asset in pack["assets"]:
        problem = source_problem(asset, brief)
        if problem:
            excluded.append(
                {
                    "asset_id": asset["id"],
                    "reason": problem,
                    "sku_evidence": asset.get("sku_evidence"),
                }
            )
            continue
        for shot in asset["shots"]:
            kind = shot["kind"]
            length = {
                "open-wide": 90,
                "open-macro": 90,
                "fold": 120,
                "bag": 150,
                "end": 90,
            }.get(kind)
            if not length:
                continue
            options = [(kind, shot.get("framing_crop"))]
            if kind == "open-wide" and shot.get("crop"):
                options.append(("open-macro", shot["crop"]))
            for label, crop in options:
                why = shot_problem(
                    asset, shot, shot["start"], shot["start"] + length, crop
                )
                if (
                    label == "open-macro"
                    and kind == "open-wide"
                    and crop
                    and crop[2] >= asset["width"]
                ):
                    why = "裁切没有放大折合动作"
                if why:
                    excluded.append(
                        {"asset_id": asset["id"], "kind": label, "reason": why}
                    )
                    continue
                matches.setdefault(label, []).append(
                    {
                        "asset_id": asset["id"],
                        "source_in": shot["start"],
                        "source_out": shot["start"] + length,
                        "crop": crop,
                        "evidence": shot["action"],
                        "source_roi": shot["roi"],
                        "shot_kind": kind,
                        "sku_evidence": asset["sku_evidence"],
                        "rights_evidence": asset["rights_evidence"],
                    }
                )
    return matches, excluded


SHOOT = {
    "open-macro": "补拍标准款侧面折合动作，约 3 秒",
    "open-wide": "补拍标准款桌面收支架全景，约 3 秒",
    "fold": "补拍标准款转轴折合全程，约 4 秒",
    "bag": "补拍标准款折好后收进通勤包，约 5 秒",
    "end": "补拍标准款收纳后的商品收尾，约 3 秒",
}


def timeline(pack, selection, faulty=False):
    variants = {"A": [], "B": []}
    subtitles = []
    for slot, start, end in SLOTS:
        sub = copy.deepcopy(pack["subtitles"][slot])
        box = (
            [225, 925, 630, 145]
            if slot == "fold" and faulty
            else list(sub.get("box", DEFAULT_BOX))
        )
        subtitles.append(dict(sub, id="sub-" + slot, start=start, end=end, box=box))
        for version in variants:
            key = (
                ("open-wide" if version == "A" else "open-macro")
                if slot == "open"
                else slot
            )
            cid = "open-" + version if slot == "open" else slot
            variants[version].append(
                dict(copy.deepcopy(selection[key]), id=cid, start=start, end=end)
            )
    return {
        "schema_version": 1,
        "canvas": dict(CANVAS),
        "variants": variants,
        "subtitles": subtitles,
        "audio": copy.deepcopy(pack["audio"]),
        "locks": [],
        "shared_ranges": copy.deepcopy(SHARED),
    }


def find_shot(asset, clip, kind):
    kinds = (
        ("open-wide", "open-macro")
        if kind == "open-B"
        else (("open-wide",) if kind == "open-A" else (kind,))
    )
    for shot in asset["shots"]:
        if (
            shot["kind"] in kinds
            and shot["start"] <= clip["source_in"]
            and shot["end"] >= clip["source_out"]
        ):
            return shot
    raise ValueError("没有原始动作记录覆盖该片段时间码。")


def audit(t, pack):
    if t["canvas"] != CANVAS or set(t["variants"]) != {"A", "B"}:
        raise ValueError("画布须为 1080×1920 / 30 fps / 450 帧，并包含 A/B。")
    if t.get("schema_version") != 1 or t.get("shared_ranges") != SHARED:
        raise ValueError("主体、字幕、音轨的 A/B 共享范围必须完整保留。")
    brief, product = pack["brief"], pack["product"]
    if brief["sku"] != product["sku"]:
        raise ValueError("活动和商品卡型号冲突。")
    if t["audio"] != pack["audio"] or rights(t["audio"], brief):
        raise ValueError("音轨授权或音频来源不符合本次活动。")
    assets = {a["id"]: a for a in pack["assets"]}
    for version, clips in t["variants"].items():
        if len(clips) != 4:
            raise ValueError("版本需有一个开场和三个主体镜头。")
        for clip, (slot, start, end) in zip(clips, SLOTS):
            if any(
                type(clip.get(k)) is not int
                for k in ("start", "end", "source_in", "source_out")
            ):
                raise ValueError("时间线和原片时间码必须是整数帧。")
            cid = "open-" + version if slot == "open" else slot
            if (
                clip["id"],
                clip["start"],
                clip["end"],
                clip["source_out"] - clip["source_in"],
            ) != (cid, start, end, end - start):
                raise ValueError("镜头时间码、长度或位置不符合实验锁定关系。")
            asset = assets[clip["asset_id"]]
            why = source_problem(asset, brief)
            if why:
                raise ValueError(why)
            shot = find_shot(asset, clip, cid)
            why = shot_problem(
                asset, shot, clip["source_in"], clip["source_out"], clip.get("crop")
            )
            if why:
                raise ValueError(why)
            if (
                cid == "open-B"
                and shot["kind"] == "open-wide"
                and (not clip.get("crop") or clip["crop"][2] >= asset["width"])
            ):
                raise ValueError("B 开场需要实际特写或经授权放大的折合画面。")
            clip.update(
                source_roi=shot["roi"],
                evidence=shot["action"],
                shot_kind=shot["kind"],
                sku_evidence=asset["sku_evidence"],
                rights_evidence=asset["rights_evidence"],
            )
    if t["variants"]["A"][1:] != t["variants"]["B"][1:]:
        raise ValueError("主体画面必须共享。")
    if len(t["subtitles"]) != 4:
        raise ValueError("需要四段共享字幕。")
    for sub, (slot, start, end) in zip(t["subtitles"], SLOTS):
        if sorted(sub.get("variants", ["A", "B"])) != ["A", "B"]:
            raise ValueError("所有字幕必须由两个版本共享。")
        if (sub["id"], sub["start"], sub["end"]) != (
            "sub-" + slot,
            start,
            end,
        ) or not rect(sub["box"], 1080, 1920):
            raise ValueError("字幕区域或时间段越界。")
        fact = sub.get("fact_id")
        if fact not in brief["allowed_facts"] or product["facts"].get(fact) != sub.get(
            "text"
        ):
            raise ValueError("字幕缺少获准的商品卡原文依据：" + sub.get("text", ""))
        if fact != pack["subtitles"][slot]["fact_id"]:
            raise ValueError("字幕与该镜头动作的已确认依据不一致。")


def output_roi(asset, clip):
    x, y, w, h = clip["source_roi"]
    left, top, cw, ch = clip.get("crop") or [0, 0, asset["width"], asset["height"]]
    return [
        round((x - left) * 1080 / cw),
        round((y - top) * 1920 / ch),
        max(1, round(w * 1080 / cw)),
        max(1, round(h * 1920 / ch)),
    ]
