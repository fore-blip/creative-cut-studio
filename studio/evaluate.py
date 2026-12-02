"""Paired runs and a blind editor hand-off. See docs/evaluation.md."""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import math
import os
import secrets
import shutil
import time
from pathlib import Path

from .workflow import Workspace


def read(path):
    return json.loads(path.read_text(encoding="utf8"))


def save(path, value):
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf8"
    )


def digest(path):
    h = hashlib.sha256()
    with path.open("rb") as inp:
        for chunk in iter(lambda: inp.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def audit_proposal(timeline, manifest):
    product, brief = manifest["product"], manifest["brief"]
    assets = {a["id"]: a for a in manifest["assets"]}
    sku_errors, fact_errors = set(), set()
    for clips in timeline["variants"].values():
        for clip in clips:
            asset = assets.get(clip["asset_id"], {})
            if asset.get("sku") != brief["sku"] or not asset.get("sku_evidence"):
                sku_errors.add(clip["id"])
    for sub in timeline["subtitles"]:
        fact = sub.get("fact_id")
        if fact not in brief["allowed_facts"] or product["facts"].get(fact) != sub.get(
            "text"
        ):
            fact_errors.add(sub["id"])
    return {
        "wrong_sku_clip_ids": sorted(sku_errors),
        "unsupported_fact_cue_ids": sorted(fact_errors),
    }


def paired(root, manifests, mode, out, corpus):
    if out.exists():
        raise ValueError("请选择新的评测目录，以保留既有盲审记录")
    if not out.is_relative_to(root / "runs"):
        raise ValueError("评测输出必须位于项目 runs/ 下")
    blind = out / "blind"
    blind.mkdir(parents=True)
    rows, observations = [], []
    for i, manifest_path in enumerate(manifests, 1):
        manifest = read(manifest_path)
        evidence = {
            r["file"]: digest(root / r["file"])
            for r in [*manifest["assets"], manifest["audio"]]
        }
        manifest_hash = digest(manifest_path)
        order = ["three", "single"]
        secrets.SystemRandom().shuffle(order)
        for architecture in order:
            run = Workspace(root, run_dir=out / f"case-{i}-{architecture}")
            start = time.monotonic()
            try:
                run.import_pack(manifest, mode=mode, architecture=architecture)
                state = run.state()
                error = None
            except (ValueError, RuntimeError, OSError) as exc:
                state, error = run.state(), str(exc)
            obs = {
                "case": i,
                "architecture": architecture,
                "manifest_sha256": manifest_hash,
                "source_sha256": evidence,
                "mode": mode,
                "corpus": corpus,
                "model": os.getenv("CCS_MODEL") if mode == "model" else None,
                "call_cap": int(os.getenv("CCS_CALL_BUDGET", "6")),
                "output_token_cap_per_call": int(os.getenv("CCS_MAX_TOKENS", "1000")),
                "elapsed_sec": round(time.monotonic() - start, 2),
                "usage": state.get("usage"),
                "error": error,
                "status": state["status"],
                "blind_ids": [],
                "audit": None,
            }
            revisions = sorted(state.get("revisions", []), key=lambda r: r["id"])
            first = next(
                (
                    r
                    for r in revisions
                    if all(r.get("files", {}).get(k) for k in ("A", "B"))
                ),
                None,
            )
            if first:
                obs["audit"] = audit_proposal(first["timeline"], manifest)
                for version in ("A", "B"):
                    label = secrets.token_hex(6)
                    shutil.copyfile(
                        root / first["files"][version], blind / (label + ".mp4")
                    )
                    card = {
                        "brief": manifest["brief"],
                        "product": manifest["product"],
                        "asset_records": manifest["assets"],
                        "cut": first["timeline"]["variants"][version],
                        "subtitles": first["timeline"]["subtitles"],
                    }
                    save(blind / (label + ".json"), card)
                    rows.append(
                        {
                            "blind_id": label,
                            "first_pass": "",
                            "editor_minutes": "",
                            "note": "",
                        }
                    )
                    obs["blind_ids"].append(label)
            observations.append(obs)
            save(out / "coordinator.json", observations)
    with (blind / "ratings.csv").open("w", encoding="utf-8-sig", newline="") as dest:
        writer = csv.DictWriter(
            dest,
            lineterminator="\n",
            fieldnames=["blind_id", "first_pass", "editor_minutes", "note"],
        )
        writer.writeheader()
        writer.writerows(sorted(rows, key=lambda r: r["blind_id"]))
    return summarize(out)


def summarize(out):
    observations = read(out / "coordinator.json")
    with (out / "blind" / "ratings.csv").open(
        encoding="utf-8-sig", newline=""
    ) as source:
        scores = list(csv.DictReader(source))
    by_id = {row["blind_id"]: row for row in scores}
    ids = {key for obs in observations for key in obs["blind_ids"]}
    if len(by_id) != len(scores) or set(by_id) != ids:
        raise ValueError("评分表编号与本次送审记录不一致")
    for row in scores:
        if row["first_pass"] not in {"", "0", "1"}:
            raise ValueError("first_pass 须为 0、1 或空值")
        value = row["editor_minutes"]
        if value and (not math.isfinite(float(value)) or float(value) < 0):
            raise ValueError("剪辑师修改分钟数须为非负有限数")
    result = {}
    for architecture in ("single", "three"):
        arm = [v for v in observations if v["architecture"] == architecture]
        ratings = [by_id[k] for a in arm for k in a["blind_ids"]]
        known = [r for r in ratings if r["first_pass"]]
        minutes = [float(r["editor_minutes"]) for r in ratings if r["editor_minutes"]]
        audits = [a["audit"] for a in arm if a["audit"] is not None]
        costs = [(a.get("usage") or {}).get("cost_usd") for a in arm]
        result[architecture] = {
            "runs": len(arm),
            "runs_with_render": len(audits),
            "first_submissions": len(ratings),
            "rated_submissions": len(known),
            "first_pass_count": sum(int(r["first_pass"]) for r in known)
            if known
            else None,
            "editor_minutes_total": round(sum(minutes), 2)
            if minutes and len(minutes) == len(ratings)
            else None,
            "wrong_sku_clip_count_first_render": sum(
                len(a["wrong_sku_clip_ids"]) for a in audits
            )
            if audits
            else None,
            "unsupported_claim_count_first_render": sum(
                len(a["unsupported_fact_cue_ids"]) for a in audits
            )
            if audits
            else None,
            "model_cost_usd": sum(costs) if all(v is not None for v in costs) else None,
            "model_calls": sum((a.get("usage") or {}).get("calls", 0) for a in arm),
            "elapsed_seconds_total": round(sum(a["elapsed_sec"] for a in arm), 2),
        }
    save(out / "summary.json", result)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run")
    run.add_argument("manifests", type=Path, nargs="+")
    run.add_argument("--out", type=Path, required=True)
    run.add_argument("--mode", choices=("rules", "model"), default="rules")
    run.add_argument(
        "--corpus",
        choices=("test-cards", "held-out-footage"),
        default="test-cards",
        help="held-out-footage 由组织者确认有授权且从未参与调试",
    )
    score = sub.add_parser("score")
    score.add_argument("out", type=Path)
    args = parser.parse_args()
    if args.cmd == "score":
        result = summarize(args.out.resolve())
    else:
        result = paired(
            Path(__file__).resolve().parents[1],
            args.manifests,
            args.mode,
            args.out.resolve(),
            args.corpus,
        )
    print(json.dumps(result, indent=2, ensure_ascii=False))


if __name__ == "__main__":
    main()
