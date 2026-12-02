"""Local production workflow. SQLite is authoritative; revision files are immutable."""

from __future__ import annotations

import concurrent.futures
import contextlib
import copy
import datetime as dt
import hashlib
import json
import os
import sqlite3
import uuid
from pathlib import Path

from . import media
from . import planning as p
from .model import ROLE_TOOLS, ModelSession


class ReviewInvalidated(ValueError):
    """A completed review no longer covers the exact media or source rights."""


def now():
    return dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")


def dump(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_suffix(path.suffix + ".tmp")
    temp.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    temp.replace(path)


def checksum(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def empty():
    return {
        "status": "empty",
        "current": None,
        "revisions": [],
        "events": [],
        "assets": [],
        "locks": [],
        "shoot_list": [],
        "brief": {},
        "product": {},
        "usage": {"calls": 0, "input_tokens": 0, "output_tokens": 0, "cost_usd": 0},
    }


def event(s, role, request, result, revision=None, **extra):
    s["events"].append(
        {
            "id": len(s["events"]) + 1,
            "at": now(),
            "role": role,
            "request": request,
            "result": result,
            "revision": revision if revision is not None else s.get("current"),
            **extra,
        }
    )


def getrev(s, id_=None):
    target = s["current"] if id_ is None else id_
    for rev in s["revisions"]:
        if rev["id"] == target:
            return rev
    raise ValueError("找不到该时间线版本。")


def issue(
    code, message, version, start, end, evidence, fix, image=None, owner="director"
):
    return {
        "id": f"{code}-{version}-{start}",
        "code": code,
        "message": message,
        "version": version,
        "versions": [version],
        "start": start,
        "end": end,
        "evidence": evidence,
        "fix": fix,
        "owner": owner,
        "image": image,
    }


def pack_of(s):
    return {k: s[k] for k in ("brief", "product", "assets", "subtitles", "audio")}


def lock_value(t, key):
    for clips in t["variants"].values():
        for c in clips:
            if c["id"] == key:
                return c
    return next((sub for sub in t["subtitles"] if sub["id"] == key), None)


def changes(before, after):
    result = []
    for version, clips in after["variants"].items():
        for old, new in zip(before["variants"][version], clips):
            if old != new:
                result.append(
                    {
                        "track": "video",
                        "id": new["id"],
                        "versions": [version],
                        "start": new["start"],
                        "end": new["end"],
                        "before": old,
                        "after": new,
                        "detail": "更新镜头来源、裁切或截取时间",
                    }
                )
    for old, new in zip(before["subtitles"], after["subtitles"]):
        if old != new:
            result.append(
                {
                    "track": "subtitle",
                    "id": new["id"],
                    "versions": ["A", "B"],
                    "start": new["start"],
                    "end": new["end"],
                    "before": old,
                    "after": new,
                    "detail": "同步更新 A/B 共用字幕",
                }
            )
    return result


class Workspace:
    def __init__(self, root, run_dir=None):
        self.root = Path(root).resolve()
        self.run_dir = Path(run_dir or self.root / "runs/workspace").resolve()
        self.run_dir.relative_to(self.root)
        self.run_dir.mkdir(parents=True, exist_ok=True)
        self.db = self.run_dir / "workspace.sqlite3"
        with contextlib.closing(self._connect()) as conn:
            conn.executescript("""
              CREATE TABLE IF NOT EXISTS projects (id TEXT PRIMARY KEY, data TEXT NOT NULL);
              CREATE TABLE IF NOT EXISTS active (slot INTEGER PRIMARY KEY CHECK(slot=1), project TEXT);
            """)

    def _connect(self):
        return sqlite3.connect(self.db, timeout=300, isolation_level=None)

    def _relative(self, path):
        return str(Path(path).resolve().relative_to(self.root))

    def resolve_file(self, value):
        if not isinstance(value, str) or not value or Path(value).is_absolute():
            raise ValueError("素材路径必须相对项目根目录。")
        path = (self.root / value).resolve()
        path.relative_to(self.root)
        if not path.is_file():
            raise FileNotFoundError(value)
        return path

    def _load(self, conn):
        row = conn.execute(
            "SELECT data FROM projects JOIN active ON projects.id=active.project WHERE active.slot=1"
        ).fetchone()
        return json.loads(row[0]) if row else empty()

    def state(self):
        with contextlib.closing(self._connect()) as conn:
            return self._load(conn)

    def _save(self, conn, s):
        folder = self.root / s["folder"]
        dump(folder / "events.json", s["events"])
        dump(folder / "manifest.json", pack_of(s))
        dump(folder / "brief.json", s["brief"])
        dump(folder / "product.json", s["product"])
        conn.execute(
            "INSERT OR REPLACE INTO projects VALUES(?,?)",
            (s["project_id"], json.dumps(s, ensure_ascii=False)),
        )
        conn.execute("INSERT OR REPLACE INTO active VALUES(1,?)", (s["project_id"],))
        conn.commit()

    def demo(self, mode="rules", architecture="three"):
        media.generate_demo_assets(self.root)
        manifest_path = Path(__file__).resolve().parents[1] / "examples/demo-pack.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        return self._start(manifest, mode, architecture, True)

    def import_pack(self, manifest, mode="rules", architecture="three"):
        return self._start(copy.deepcopy(manifest), mode, architecture, False)

    def _prepare(self, pack):
        if not isinstance(pack, dict) or any(
            k not in pack for k in ("brief", "product", "assets", "audio", "subtitles")
        ):
            raise ValueError(
                "素材包缺少 brief / product / assets / audio / subtitles。"
            )
        b, product = pack["brief"], pack["product"]
        if not all(
            b.get(k) for k in ("title", "audience", "sku", "allowed_facts", "variable")
        ) or b["sku"] != product.get("sku"):
            raise ValueError(
                "简报必填受众、型号、创意变量、卖点和标题；商品卡型号需一致。"
            )
        if p.day(b["valid_from"]) > p.day(b["valid_to"]):
            raise ValueError("活动有效期倒置。")
        for slot, _, _ in p.SLOTS:
            sub = pack["subtitles"][slot]
            if (
                sub["fact_id"] not in b["allowed_facts"]
                or product["facts"].get(sub["fact_id"]) != sub["text"]
            ):
                raise ValueError("字幕超出允许的商品事实：" + slot)
        if not isinstance(pack["assets"], list) or len(pack["assets"]) > 100:
            raise ValueError("每次支持最多 100 条素材。")
        ids = set()
        for a in pack["assets"]:
            if not a.get("id") or a["id"] in ids:
                raise ValueError("素材 ID 为空或重复。")
            ids.add(a["id"])
            if not isinstance(a.get("shots"), list):
                raise ValueError("每条视频必须包含人工确认或制作记录的镜头清单。")
            for shot in a["shots"]:
                if not all(type(shot.get(k)) is int for k in ("start", "end")):
                    raise ValueError("原片时间码须为整数帧，end 不含在区间内。")
            a.pop("unavailable", None)
            try:
                path = self.resolve_file(a["file"])
            except FileNotFoundError:
                a.update(unavailable="原片文件缺失", width=0, height=0, frames=0)
                continue
            info = media.probe(path)
            a.update({k: info[k] for k in ("width", "height", "frames", "fps")})
            if abs(a["fps"] - 30) > 0.0001:
                a["unavailable"] = "原片必须先转为 30 fps 恒定帧率并重新标注时间码"
            a["aspect"] = f"{a['width']}×{a['height']}"
            a["sha256"] = checksum(path)
        audio_path = self.resolve_file(pack["audio"]["file"])
        pack["audio"]["sha256"] = checksum(audio_path)
        if p.rights(pack["audio"], b):
            raise ValueError("音轨：" + p.rights(pack["audio"], b))
        return pack

    def _start(self, pack, mode, architecture, demo):
        if mode not in ("rules", "model") or architecture not in ("single", "three"):
            raise ValueError("不支持的运行模式或 Agent 架构。")
        pack = self._prepare(pack)
        pid = "s-" + uuid.uuid4().hex[:12]
        folder = self.run_dir / pid
        folder.mkdir()
        s = empty()
        s.update(
            pack_of(pack),
            project_id=pid,
            folder=self._relative(folder),
            mode=mode,
            architecture=architecture,
            is_test_card=demo,
            model=os.getenv("CCS_MODEL") if mode == "model" else None,
            requests={},
            model_history=[],
            rework_rounds=0,
            created_at=now(),
            name=pack.get("name", pack["brief"]["title"]),
        )
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                self._produce(s, demonstration=demo)
            except Exception as exc:
                s["status"] = "needs_editor"
                event(
                    s,
                    "system",
                    "工作流中止",
                    {"error": str(exc), "type": type(exc).__name__},
                )
                self._save(conn, s)
                raise
            self._save(conn, s)
        return s

    def _model(self, s):
        if s["mode"] != "model":
            return None

        def attempted(role, request, labels):
            s["usage"]["calls"] += 1
            for k in ("input_tokens", "output_tokens", "cost_usd"):
                s["usage"][k] = None
            event(
                s,
                role,
                "调用视觉模型",
                {"task": request, "images": labels, "model": s["model"]},
            )

        return ModelSession(
            s["architecture"],
            s["model_history"],
            s["usage"]["calls"],
            on_attempt=attempted,
            on_complete=lambda trace: self._trace(s, trace),
        )

    def _trace(self, s, trace):
        s["model_history"].append(trace)
        usage = s["usage"]
        usage["completed_calls"] = len(s["model_history"])
        for k in ("input_tokens", "output_tokens", "cost_usd"):
            values = [t[k] for t in s["model_history"]]
            usage[k] = (
                sum(values)
                if len(values) == usage["calls"] and all(v is not None for v in values)
                else None
            )

    def _source_images(self, s):
        imgs = []
        folder = self.root / s["folder"] / "index"
        folder.mkdir(exist_ok=True)
        for i, a in enumerate(s["assets"]):
            if p.rights(a, s["brief"]):
                continue
            for j, sh in enumerate(a["shots"]):
                if (
                    sh["start"] < 0
                    or sh["end"] <= sh["start"]
                    or sh["end"] > a["frames"]
                ):
                    continue
                for k in [
                    sh["start"],
                    (sh["start"] + sh["end"] - 1) // 2,
                    sh["end"] - 1,
                ]:
                    path = folder / f"{i}-{j}-{k}.jpg"
                    media.extract_frame(
                        self.resolve_file(a["file"]), k, path, max_width=400
                    )
                    imgs.append((f"{a['id']} | {sh['kind']} | source frame {k}", path))
        return imgs

    def _initial(self, s, model):
        def index():
            if model:
                return model.ask(
                    "material",
                    "观察每个已标注片段三帧中的动作。逐个返回 {shots:[{asset_id,kind,start,visible:true或false,observation}]}。缺少证据写 false。",
                    {"records": s["assets"]},
                    self._source_images(s),
                )
            return {
                "records": len(s["assets"]),
                "source": "人工镜头描述与原创测试卡制作记录"
                if s["is_test_card"]
                else "导入包的人工镜头描述",
            }, None

        def draft():
            if model:
                return model.ask(
                    "director",
                    "根据受众与允许的卖点提出分镜意图；只返回 {storyboard:[...],questions:[...]}，证据确认前不得锁镜。",
                    {"brief": s["brief"], "product": s["product"]},
                )
            return {
                "storyboard": ["桌面全景 / 折叠特写", "折起", "收进包", "商品收尾"],
                "questions": ["索取折合特写的型号、时间码、裁切授权和最低像素。"],
            }, None

        if s["architecture"] == "three":
            with concurrent.futures.ThreadPoolExecutor(max_workers=2) as executor:
                a, b = executor.submit(index), executor.submit(draft)
                indexed, drafted = a.result(), b.result()
        else:
            indexed, drafted = index(), draft()
        for role, req, (result, trace) in (
            ("material", "索引原片、动作、型号及授权依据", indexed),
            ("director", "根据受众和活动简报提出分镜初稿", drafted),
        ):
            event(s, role, req, result, tools=ROLE_TOOLS[role])
        if model:
            observations = {
                (v["asset_id"], v["kind"], v["start"]): v
                for v in indexed[0].get("shots", [])
            }
            for a in s["assets"]:
                for sh in a["shots"]:
                    obs = observations.get((a["id"], sh["kind"], sh["start"]), {})
                    sh["visible"] = obs.get("visible") is True
                    sh["observation"] = obs.get(
                        "observation", "模型没有返回该片段的动作依据"
                    )

    def _produce(self, s, demonstration=False, rerun=False):
        model = self._model(s)
        if not rerun:
            self._initial(s, model)
        pack = pack_of(s)
        opts, rejected = p.candidates(pack)
        if not rerun:
            proposals = [
                dict(
                    asset_id=a["id"],
                    sku=a["sku"],
                    source_in=sh["start"],
                    source_out=sh["end"],
                )
                for a in s["assets"]
                for sh in a["shots"]
                if sh["kind"] == "open-macro"
            ]
            proposal = {
                "canvas": dict(p.CANVAS),
                "variants": {"A": [], "B": []},
                "subtitles": [],
                "audio": s["audio"],
                "locks": [],
            }
            for v, kind in (("A", "open-wide"), ("B", "open-macro")):
                for a in s["assets"]:
                    match = next((sh for sh in a["shots"] if sh["kind"] == kind), None)
                    if match:
                        proposal["variants"][v].append(
                            {
                                "id": "open-" + v,
                                "asset_id": a["id"],
                                "start": 0,
                                "end": 90,
                                "source_in": match["start"],
                                "source_out": match["start"] + 90,
                                "crop": None,
                            }
                        )
                        break
                for slot, start, end in p.SLOTS[1:]:
                    if opts.get(slot):
                        proposal["variants"][v].append(
                            dict(opts[slot][0], id=slot, start=start, end=end)
                        )
            s["revisions"].append(
                {
                    "id": 0,
                    "label": "最初分镜提案",
                    "status": "proposal",
                    "timeline": proposal,
                    "issues": [],
                    "files": {},
                    "changes": [],
                    "review": {},
                    "created_at": now(),
                    "parent": None,
                }
            )
            s["current"] = 0
            event(
                s,
                "director",
                "初稿索取两种开场和共用主体",
                {"unverified_macro_candidates": proposals, "status": "待验证素材"},
            )
        event(
            s,
            "material",
            "校验 SKU、授权、时间码及像素",
            {"excluded": rejected, "candidates": opts},
        )
        if any(x.get("reason", "").startswith("型号冲突") for x in rejected):
            event(
                s,
                "director",
                "标准款全景里有没有足够清晰的同一动作，可以裁出特写？",
                {
                    "required": [
                        "同一型号",
                        "动作完整可见",
                        "至少 1080×1920",
                        "明确裁切授权",
                    ]
                },
            )
            event(
                s,
                "material",
                "返回原片裁切与动作证据",
                {
                    "candidates": opts.get("open-macro", []),
                    "missing": []
                    if opts.get("open-macro")
                    else [p.SHOOT["open-macro"]],
                },
            )
        s["shoot_list"] = [text for key, text in p.SHOOT.items() if not opts.get(key)]
        if s["shoot_list"]:
            s["status"] = "needs_shoot"
            event(s, "director", "提交补拍清单，等待运营决定", s["shoot_list"])
            return
        selection = {key: choices[0] for key, choices in opts.items()}
        if model:
            result, trace = model.ask(
                "director",
                "逐个选择已验证的候选片段，返回 {choices:{'open-wide':0,'open-macro':0,'fold':0,'bag':0,'end':0},reason:'...'}。数字是相应候选列表从 0 起的下标。",
                {"brief": s["brief"], "candidates": opts, "excluded": rejected},
            )
            for key in p.SHOOT:
                idx = result.get("choices", {}).get(key)
                if type(idx) is not int or idx < 0 or idx >= len(opts[key]):
                    raise ValueError("编导模型没有选择有证据的候选：" + key)
                selection[key] = opts[key][idx]
            event(s, "director", "锁定证据齐备的候选", result)
        t = p.timeline(pack, selection, faulty=demonstration)
        base = getrev(s)
        if base["id"] > 0:
            # Keep all existing edits, including subtitle placement and selected alternate shots.
            # Only replace a clip whose current source has become unusable.
            previous = copy.deepcopy(base["timeline"])
            for version in t["variants"]:
                for j, clip in enumerate(previous["variants"][version]):
                    probe = copy.deepcopy(t)
                    probe["variants"][version][j] = clip
                    if j:
                        probe["variants"]["A"][j] = probe["variants"]["B"][j] = clip
                    try:
                        p.audit(probe, pack)
                    except (ValueError, KeyError):
                        continue
                    t["variants"][version][j] = copy.deepcopy(clip)
            t["subtitles"] = previous["subtitles"]
            self._check_locks(s, t)
        change = (
            changes(base["timeline"], t)
            if base["id"]
            else [
                {
                    "track": "video",
                    "id": "open-B",
                    "start": 0,
                    "end": 90,
                    "versions": ["B"],
                    "detail": "据型号与裁切记录确认 B 开场",
                    "before": base["timeline"]["variants"]["B"][:1],
                    "after": t["variants"]["B"][0],
                }
            ]
        )
        self._render(
            s,
            t,
            "证据确认 · 首次成片" if not rerun else "素材变动 · 局部重剪",
            change,
            model,
        )
        while getrev(s)["issues"] and s["rework_rounds"] < 2:
            relevant = [
                i for i in getrev(s)["issues"] if i["code"] == "subtitle_occlusion"
            ]
            if not relevant:
                break
            t = copy.deepcopy(getrev(s)["timeline"])
            if not self._fix_subtitles(s, t, relevant, model):
                break
            self._check_locks(s, t)
            s["rework_rounds"] += 1
            self._render(
                s,
                t,
                f"字幕位置修订 · 第 {s['rework_rounds']} 轮",
                changes(getrev(s)["timeline"], t),
                model,
            )

    def _check_locks(self, s, t):
        before = getrev(s)["timeline"]
        for key in s["locks"]:
            old = lock_value(before, key)
            if old and "asset_id" in old:
                source = next(
                    (a for a in s["assets"] if a["id"] == old["asset_id"]), {}
                )
                historical = getrev(s).get("source_hashes", {}).get(old["asset_id"])
                if historical and historical != source.get("sha256"):
                    raise ValueError("锁定镜头的原片指纹已经变化：" + key)
            if old != lock_value(t, key):
                raise ValueError("改动触及人工锁定项目：" + key)

    def _fix_subtitles(self, s, t, issues, model=None):
        modified = False
        positions = {}
        for sub in t["subtitles"]:
            if sub["id"] in s["locks"] or not any(
                i["start"] < sub["end"] and i["end"] > sub["start"] for i in issues
            ):
                continue
            rois = [
                p.output_roi(
                    next(a for a in s["assets"] if a["id"] == c["asset_id"]), c
                )
                for clips in t["variants"].values()
                for c in clips
                if c["start"] == sub["start"]
            ]
            for y in (1510, 1300, 320, 150):
                new_box = [sub["box"][0], y, sub["box"][2], sub["box"][3]]
                if (
                    p.rect(new_box, 1080, 1920)
                    and not any(p.intersects(new_box, r) for r in rois)
                    and new_box != sub["box"]
                ):
                    positions.setdefault(sub["id"], []).append(new_box)
        choices = {sid: 0 for sid in positions}
        if model and positions:
            result, _ = model.ask(
                "director",
                "仅修订遮挡的共享字幕，为每条字幕在允许坐标清单里选一个下标。返回 {positions:{字幕ID:从0起的数字}}。",
                {"issues": issues, "allowed_boxes": positions, "locks": s["locks"]},
            )
            choices = result.get("positions", {})
        for sub in t["subtitles"]:
            sid = sub["id"]
            if sid in positions:
                idx = choices.get(sid)
                if type(idx) is not int or not 0 <= idx < len(positions[sid]):
                    raise ValueError("编导未返回允许的修订坐标，请交给剪辑师。")
                sub["box"] = positions[sid][idx]
                modified = True
        if modified:
            event(
                s,
                "director",
                "只移动遮挡动作的字幕，A/B 同步；重新渲染复核",
                {"issue_ids": [i["id"] for i in issues]},
            )
        return modified

    def _review(self, s, t, folder, model):
        import numpy as np
        from PIL import Image

        metrics = media.inspect_pair(self.root, folder)
        assets = {a["id"]: a for a in s["assets"]}
        observations, problems, images = [], [], []
        evidence_dir = folder / "evidence"
        evidence_dir.mkdir(exist_ok=True)
        for version, clips in t["variants"].items():
            for clip in clips:
                src = assets[clip["asset_id"]]
                roi = p.output_roi(src, clip)
                frame = (clip["start"] + clip["end"]) // 2
                prefix = version + "-" + str(clip["start"])
                output = folder / (version + ".mp4")
                crop = evidence_dir / (prefix + "-roi.jpg")
                source_image = evidence_dir / (prefix + "-source.jpg")
                full = evidence_dir / (prefix + ".jpg")
                sub = next(
                    sub for sub in t["subtitles"] if sub["start"] == clip["start"]
                )
                measured = media.inspect_region(output, frame, roi, crop)
                measured["evidence"] = self._relative(crop)
                media.extract_frame(output, frame, full, max_width=450)
                source_frame = clip["source_in"] + frame - clip["start"]
                media.extract_frame(
                    self.resolve_file(src["file"]),
                    source_frame,
                    source_image,
                    roi=clip["source_roi"],
                    max_width=360,
                )
                with Image.open(source_image) as a, Image.open(crop) as b:
                    a = np.asarray(a.convert("RGB").resize((32, 32)), dtype=float)
                    b = np.asarray(b.convert("RGB").resize((32, 32)), dtype=float)
                    mae = round(float(np.abs(a - b).mean()), 2)
                intersects = p.intersects(sub["box"], roi)
                # Test cards reserve the caption accent; arbitrary real scenes can naturally contain that colour.
                occluded = intersects and (
                    measured["caption_detected"] or not s["is_test_card"]
                )
                pixel_match = media.compare_frame(
                    self.resolve_file(src["file"]),
                    source_frame,
                    clip.get("crop"),
                    output,
                    frame,
                    sub["box"],
                    roi,
                )
                row = {
                    "pixel_match": pixel_match,
                    "version": version,
                    "start": clip["start"],
                    "end": clip["end"],
                    "frame": frame,
                    "asset_id": src["id"],
                    "sku": src["sku"],
                    "sku_evidence": src["sku_evidence"],
                    "action": clip["evidence"],
                    "source_frame": source_frame,
                    "source_roi": clip["source_roi"],
                    "source_image": self._relative(source_image),
                    "image": self._relative(full),
                    "crop": self._relative(crop),
                    "subtitle": sub["text"],
                    "fact_id": sub["fact_id"],
                    "roi_rgb_mae": mae,
                    "crop_measurement": measured,
                    "declared_box_overlap": intersects,
                }
                observations.append(row)
                if occluded:
                    evidence = (
                        f"成片第 {frame} 帧，动作区域 {roi}；字幕框 {sub['box']}。"
                        f"独立裁切中字幕标记占 {measured['caption_fraction']:.2%}。"
                        if s["is_test_card"]
                        else f"第 {frame} 帧成片的独立 ROI 已保存，字幕框与人工确认的动作区域相交。"
                    )
                    problems.append(
                        issue(
                            "subtitle_occlusion",
                            "字幕遮住转轴"
                            if clip["id"] == "fold"
                            else "字幕覆盖动作区域",
                            version,
                            clip["start"],
                            clip["end"],
                            evidence,
                            "仅移动此段共享字幕，保留画面与音轨。",
                            self._relative(crop),
                        )
                    )
                if not pixel_match["matched"] or (not occluded and mae > 26):
                    problems.append(
                        issue(
                            "source_mismatch",
                            "成片动作区域和引用原片不一致",
                            version,
                            clip["start"],
                            clip["end"],
                            f"第 {frame} 帧与原片第 {source_frame} 帧的全画面平均误差 {pixel_match['reference_mae_255']}/255；独立 ROI 误差 {mae}/255。",
                            "复核原片时间码与裁切。",
                            self._relative(crop),
                            "material",
                        )
                    )
                if model:
                    for sample in (clip["start"], frame, clip["end"] - 1):
                        shot_path = (
                            full
                            if sample == frame
                            else evidence_dir / (prefix + "-" + str(sample) + ".jpg")
                        )
                        if sample != frame:
                            media.extract_frame(
                                output, sample, shot_path, max_width=350
                            )
                        images.append((f"{version} 帧 {sample}，成片", shot_path))
                    images.append((f"{version} 帧 {frame}，独立动作裁切", crop))
        if not metrics["passed"]:
            problems.append(
                issue(
                    "media_rules",
                    "成片格式或 A/B 对照校验失败",
                    "A/B",
                    0,
                    450,
                    json.dumps(metrics, ensure_ascii=False),
                    "依据逐帧校验结果重新编码并复核。",
                )
            )
        if model:
            report, trace = model.ask(
                "reviewer",
                "按时间判断所见动作与字幕是否一致，检查字幕遮挡与来源。返回 {issues:[{code:'subtitle_occlusion'|'action_mismatch'|'source_mismatch',version:'A'|'B',start:帧,end:帧,message:'...',evidence:'...',fix:'...'}]}，没有问题返回空列表。",
                {
                    "timeline": t,
                    "metrics": metrics,
                    "regions": observations,
                    "rule_issues": problems,
                },
                images,
            )
            if not isinstance(report.get("issues"), list):
                raise ValueError("模型审片未返回有效的问题清单。")
            for item in report["issues"]:
                code, v, start, end = (
                    item[k] for k in ("code", "version", "start", "end")
                )
                if (
                    v not in ("A", "B")
                    or type(start) is not int
                    or type(end) is not int
                    or not 0 <= start < end <= 450
                ):
                    raise ValueError("模型审片返回了无效的成片时间码。")
                if any(
                    i["code"] == code
                    and i["version"] == v
                    and i["start"] <= start < i["end"]
                    for i in problems
                ):
                    continue
                obs = next(
                    o
                    for o in observations
                    if o["version"] == v and o["start"] <= start < o["end"]
                )
                problems.append(
                    issue(
                        code,
                        item["message"],
                        v,
                        start,
                        end,
                        item["evidence"],
                        item["fix"],
                        obs["image"],
                        "material" if code == "source_mismatch" else "director",
                    )
                )
        return {
            "passed": not problems,
            "metrics": metrics,
            "observations": observations,
            "issues": problems,
            "scope": (
                "视觉模型查看每镜头首/中/末帧与独立动作裁切。"
                if model
                else "规则模式；动作含义与型号依据来自已确认记录。独立比较成片与原片对应位置像素，语义由人最终复核。"
            ),
            "at": now(),
        }

    def _render(self, s, t, label, change, model=None):
        self._verify_sources(s, t)
        p.audit(t, pack_of(s))
        t["locks"] = list(s["locks"])
        rid = max((r["id"] for r in s["revisions"]), default=0) + 1
        folder = self.root / s["folder"] / f"r{rid:03d}"
        folder.mkdir(exist_ok=True)
        assets = {a["id"]: a for a in s["assets"]}
        revision = {
            "id": rid,
            "parent": s["current"],
            "label": label,
            "created_at": now(),
            "timeline": t,
            "issues": [],
            "files": {},
            "changes": change,
            "review": {},
            "status": "rendering",
        }
        rendered = media.render(self.root, t, assets, folder)
        review = self._review(s, t, folder, model)
        review["cache"] = rendered["cache"]
        revision.update(
            issues=review["issues"],
            review=review,
            status="review_failed" if review["issues"] else "awaiting_approval",
        )
        for key, filename in dict(
            rendered["files"],
            timeline="timeline.json",
            review="review.json",
            changes="changes.json",
            poster_A="A.jpg",
            poster_B="B.jpg",
            sources="sources.json",
        ).items():
            revision["files"][key] = self._relative(folder / filename)
        revision["source_hashes"] = {
            c["asset_id"]: assets[c["asset_id"]]["sha256"]
            for clips in t["variants"].values()
            for c in clips
        }
        revision["media_hashes"] = {
            v: checksum(folder / (v + ".mp4")) for v in ("A", "B", "body")
        }
        dump(folder / "timeline.json", t)
        dump(
            folder / "sources.json",
            {
                "brief": s["brief"],
                "product": s["product"],
                "audio": s["audio"],
                "assets": [assets[k] for k in revision["source_hashes"]],
            },
        )
        dump(folder / "review.json", review)
        dump(
            folder / "changes.json",
            {
                "revision": rid,
                "parent": s["current"],
                "interval_units": "frames [start,end) @30fps",
                "changes": change,
            },
        )
        s["revisions"].append(revision)
        s["current"], s["status"] = (
            rid,
            "needs_editor" if review["issues"] else "awaiting_approval",
        )
        event(
            s,
            "reviewer",
            "打开成片、独立动作裁切并检查规则与来源",
            {
                "passed": review["passed"],
                "issues": review["issues"],
                "metrics": review["metrics"],
                "scope": review["scope"],
                "report": revision["files"]["review"],
            },
            tools=ROLE_TOOLS["reviewer"],
        )

    def _verify_sources(self, s, t):
        assets = {a["id"]: a for a in s["assets"]}
        referenced = {c["asset_id"] for clips in t["variants"].values() for c in clips}
        for a in [assets[k] for k in referenced] + [s["audio"]]:
            if checksum(self.resolve_file(a["file"])) != a.get("sha256"):
                raise ValueError(
                    "源文件与登记指纹不一致，请重新导入并送审：" + a["file"]
                )

    def _rebase(self, s, payload, keys):
        base = payload.get("base_revision", s["current"])
        if type(base) is not int:
            raise ValueError("base_revision 应为整数。")
        if base == s["current"]:
            return
        old = getrev(s, base)
        curr = getrev(s)
        if not keys or any(
            lock_value(old["timeline"], k) != lock_value(curr["timeline"], k)
            for k in keys
        ):
            raise ValueError("此轨道已被其他修订更改，请对齐当前版本后再提交。")
        event(
            s,
            "director",
            "将过期修改对齐当前时间线",
            {"base": base, "onto": s["current"], "unchanged_targets": keys},
        )

    def _edit(self, s, data):
        rev = getrev(s)
        t = copy.deepcopy(rev["timeline"])
        op = data.get("operation") or {}
        kind = op.get("kind", "auto")
        target = op.get("subtitle_id", op.get("clip_id"))
        self._rebase(s, data, [target] if target else [])
        if kind == "auto":
            if s["rework_rounds"] >= 2:
                raise ValueError("自动返工已到两轮，请由剪辑师明确修改或驳回。")
            if not self._fix_subtitles(
                s,
                t,
                [i for i in rev["issues"] if i["code"] == "subtitle_occlusion"],
                self._model(s),
            ):
                raise ValueError("没有可自动修复的字幕问题，请提交具体的剪辑修改。")
            s["rework_rounds"] += 1
        elif kind == "subtitle":
            sub = next((c for c in t["subtitles"] if c["id"] == target), None)
            if not sub:
                raise ValueError("找不到指定字幕。")
            sub["box"] = op["box"]
        elif kind == "clip":
            found = False
            for clips in t["variants"].values():
                for c in clips:
                    if c["id"] == target:
                        found = True
                        c["asset_id"] = op.get("asset_id", c["asset_id"])
                        c["source_in"] = op.get("source_in", c["source_in"])
                        c["source_out"] = c["source_in"] + c["end"] - c["start"]
                        c["crop"] = op.get("crop", c["crop"])
            if not found:
                raise ValueError("找不到指定镜头。")
        elif kind == "timeline":
            t = copy.deepcopy(op["timeline"])
        else:
            raise ValueError("未知的时间线操作。")
        p.audit(t, pack_of(s))
        self._check_locks(s, t)
        diff = changes(rev["timeline"], t)
        if diff:
            self._render(
                s,
                t,
                "剪辑师修订" if kind != "auto" else "字幕修订",
                diff,
                self._model(s),
            )

    def _invalidate(self, s, reason, predicate):
        ids = []
        for rev in s["revisions"]:
            if rev["id"] > 0 and predicate(rev):
                rev["status"] = "needs_review"
                rev.setdefault("invalidations", []).append(
                    {"at": now(), "reason": reason}
                )
                ids.append(rev["id"])
        if s["current"] in ids:
            s["status"] = "needs_review"
        return ids

    def _update_product(self, s, payload):
        self._rebase(s, payload, [])
        pack = copy.deepcopy(pack_of(s))
        for field in ("product", "brief", "subtitles"):
            if field in payload:
                pack[field] = copy.deepcopy(payload[field])
        if "subtitles" not in payload:
            for sub in pack["subtitles"].values():
                if sub["fact_id"] in pack["product"]["facts"]:
                    sub["text"] = pack["product"]["facts"][sub["fact_id"]]
        if pack["product"]["sku"] != pack["brief"]["sku"]:
            raise ValueError("请同时更新商品卡与简报的型号。")
        before = copy.deepcopy(getrev(s)["timeline"])
        # Retain the new authoritative card even if it blocks every previous version.
        self._invalidate(s, "商品资料或活动简报变更", lambda r: True)
        s.update(pack)
        s["rework_rounds"] = 0
        event(
            s,
            "material",
            "更新可信商品卡和活动资料",
            {"sku": pack["product"]["sku"], "facts": pack["product"]["facts"]},
        )
        try:
            for sub in before["subtitles"]:
                replacement = pack["subtitles"][sub["id"][4:]]
                sub.update(text=replacement["text"], fact_id=replacement["fact_id"])
            self._check_locks(s, before)
            p.audit(before, pack)
        except (KeyError, ValueError) as exc:
            s["status"] = "needs_editor"
            event(s, "director", "资料变更需要重新选镜或确认文案", {"reason": str(exc)})
            return
        delta = changes(getrev(s)["timeline"], before)
        self._render(s, before, "商品资料更新 · 重新送审", delta, self._model(s))

    def _update_assets(self, s, payload):
        self._rebase(s, payload, [])
        updates = payload.get("assets")
        if not isinstance(updates, list) or not updates:
            raise ValueError("请提交需要新增或替换的素材记录。")
        pack = copy.deepcopy(pack_of(s))
        provided = dict(pack, assets=copy.deepcopy(updates))
        self._prepare(provided)
        existing = {a["id"]: a for a in pack["assets"]}
        changed = {a["id"] for a in provided["assets"] if a != existing.get(a["id"])}
        if not changed:
            return
        for a in provided["assets"]:
            existing[a["id"]] = a
        pack["assets"] = list(existing.values())
        if len(pack["assets"]) > 100:
            raise ValueError("每个项目最多可索引 100 条素材。")
        ids = self._invalidate(
            s,
            "引用的素材记录或文件更新",
            lambda r: bool(set(r["source_hashes"]) & changed),
        )
        s.update(pack)
        s["rework_rounds"] = 0
        event(
            s,
            "material",
            "索引新增或替换的素材",
            {"changed": sorted(changed), "affected_revisions": ids},
        )
        try:
            if s["mode"] == "model":
                self._initial(s, self._model(s))
            self._produce(s, rerun=True)
        except (ValueError, KeyError) as exc:
            s["status"] = "needs_editor"
            event(s, "director", "素材更新后需剪辑师复核", {"reason": str(exc)})

    def _act(self, s, kind, data):
        if s["status"] == "empty":
            raise ValueError("请先导入素材或运行演示。")
        if kind in ("lock", "unlock"):
            key = data["clip_id"]
            self._rebase(s, data, [key])
            if not lock_value(getrev(s)["timeline"], key):
                raise ValueError("找不到可锁定的轨道项目。")
            if kind == "lock" and key not in s["locks"]:
                s["locks"].append(key)
            if kind == "unlock" and key in s["locks"]:
                s["locks"].remove(key)
            event(
                s,
                "human",
                "锁定镜头或字幕" if kind == "lock" else "解锁镜头或字幕",
                {"id": key},
            )
        elif kind == "withdraw":
            a = next((a for a in s["assets"] if a["id"] == data["asset_id"]), None)
            if not a:
                raise ValueError("找不到该素材。")
            if not a.get("withdrawn"):
                a["withdrawn"] = True
                ids = self._invalidate(
                    s, "已撤回 " + a["id"], lambda r: a["id"] in r["source_hashes"]
                )
                event(
                    s,
                    "material",
                    "撤回素材并重新打开所有引用版本的审片状态",
                    {"asset_id": a["id"], "affected_revisions": ids},
                )
        elif kind == "rerun":
            self._rebase(s, data, [])
            if s["rework_rounds"] >= 2 and s["status"] == "needs_editor":
                raise ValueError("自动返工已到两轮，请由剪辑师确认或明确修改。")
            self._produce(s, rerun=True)
        elif kind == "repair":
            self._edit(s, data)
        elif kind == "update_product":
            self._update_product(s, data)
        elif kind == "update_assets":
            self._update_assets(s, data)
        elif kind in ("approve", "check_export"):
            self._rebase(s, data, [])
            rev = getrev(s)
            if data.get("revision", rev["id"]) != rev["id"]:
                raise ValueError("只能确认或导出当前版本。")
            if s["status"] not in (
                ("approved",)
                if kind == "check_export"
                else ("awaiting_approval", "approved")
            ) or not rev["review"].get("passed"):
                raise ValueError("当前版本须先通过审片并由人确认送审。")
            try:
                self._verify_sources(s, rev["timeline"])
                p.audit(rev["timeline"], pack_of(s))
                for v, digest in rev["media_hashes"].items():
                    if checksum(self.resolve_file(rev["files"][v])) != digest:
                        raise ValueError("成片与通过审片时的指纹不一致，请重新渲染。")
            except (OSError, ValueError, KeyError) as exc:
                reason = "交付前复核失效：" + str(exc)
                affected = self._invalidate(s, reason, lambda r: r["id"] == rev["id"])
                event(
                    s,
                    "reviewer",
                    "重新打开来源或成片已变化的版本",
                    {"reason": reason, "affected_revisions": affected},
                )
                raise ReviewInvalidated(reason) from exc
            if kind == "approve" and s["status"] != "approved":
                s["status"] = rev["status"] = "approved"
                rev["approval"] = {
                    "at": now(),
                    "actor": "human",
                    "purpose": "确认送审",
                    "note": str(data.get("note", "")),
                }
                event(
                    s,
                    "human",
                    "确认最终送审；是否投放由负责人另行决定",
                    rev["approval"],
                )
        elif kind == "reject":
            self._rebase(s, data, [])
            if data.get("revision", s["current"]) != s["current"]:
                raise ValueError("驳回的版本已过期，请查看当前成片。")
            reason = str(data.get("reason", "")).strip()
            if not reason:
                raise ValueError("请填写驳回原因。")
            rev = getrev(s)
            s["status"] = rev["status"] = "rejected"
            event(
                s,
                "human",
                "驳回成片",
                {"reason": reason, "owner": "director", "revision": rev["id"]},
            )
        else:
            raise ValueError("未知操作：" + kind)

    def action(self, kind, payload=None):
        data = payload or {}
        with contextlib.closing(self._connect()) as conn:
            conn.execute("BEGIN IMMEDIATE")
            s = self._load(conn)
            token = data.get("request_id")
            signature = json.dumps([kind, data], sort_keys=True, ensure_ascii=False)
            if token and token in s.get("requests", {}):
                if s["requests"][token]["signature"] != signature:
                    raise ValueError("同一 request_id 已用于不同修改。")
                return s
            old_calls = s["usage"]["calls"]
            try:
                self._act(s, kind, data)
            except ReviewInvalidated:
                self._save(conn, s)
                raise
            except Exception as exc:
                if s["usage"]["calls"] > old_calls:
                    s["status"] = "needs_editor"
                    event(
                        s,
                        "system",
                        "修改需要人工处理",
                        {"error": str(exc), "type": type(exc).__name__},
                    )
                    self._save(conn, s)
                raise
            if token:
                s["requests"][token] = {
                    "signature": signature,
                    "revision": s["current"],
                }
            if kind != "check_export":
                self._save(conn, s)
            return s
