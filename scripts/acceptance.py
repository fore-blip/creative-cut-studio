"""Exercise the real render, revision and rights paths in a disposable project."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio.workflow import Workspace


def require_failure(fn):
    try:
        fn()
    except (ValueError, FileNotFoundError):
        return
    raise AssertionError("invalid request was accepted")


def verify(tmp):
    shutil.copytree(ROOT / "assets", tmp / "assets")
    ws = Workspace(tmp)
    s = ws.demo()
    initial, failed, fixed = s["revisions"]
    assert s["status"] == "awaiting_approval" and fixed["review"]["passed"]
    assert initial["timeline"]["variants"]["B"][0]["asset_id"] == "PRO-MACRO"
    assert failed["issues"] and all(
        i["code"] == "subtitle_occlusion" for i in failed["issues"]
    )
    assert len(fixed["changes"]) == 1 and fixed["changes"][0]["track"] == "subtitle"
    assert failed["timeline"]["variants"] == fixed["timeline"]["variants"]
    assert (
        fixed["timeline"]["variants"]["B"][0]["asset_id"],
        fixed["timeline"]["variants"]["B"][0]["source_in"],
    ) == ("STD-WIDE", 30)
    assert fixed["timeline"]["variants"]["B"][0]["crop"] == [270, 480, 1080, 1920]
    for v in ("A", "B"):
        assert all(
            c["asset_id"] != "PRO-MACRO" for c in fixed["timeline"]["variants"][v]
        )
    metrics = fixed["review"]["metrics"]
    assert (
        metrics["passed"]
        and metrics["changed_opening_frames"] == 90
        and metrics["body_frames"] == 360
    )
    assert metrics["audio_identical"] and metrics["body_identical"]
    checks = [
        "排除错型号特写与验证授权裁切",
        "故障 MP4 真实 ROI 检出与单字幕同步修复",
        "450 帧与共用主体、解码 PCM 核验",
    ]
    base = s["current"]
    require_failure(lambda: ws.action("check_export", {"revision": base}))
    ws.action("lock", {"clip_id": "end", "base_revision": base})
    end = fixed["timeline"]["variants"]["A"][-1]
    patch = {
        "request_id": "caption-retry",
        "base_revision": base,
        "operation": {
            "kind": "subtitle",
            "subtitle_id": "sub-bag",
            "box": [170, 1430, 740, 145],
        },
    }
    edited = ws.action("repair", patch)
    assert edited["current"] == base + 1
    assert ws.action("repair", patch)["current"] == edited["current"]
    assert edited["revisions"][-1]["timeline"]["variants"]["A"][-1] == end
    rebased = ws.action(
        "repair",
        {
            "request_id": "another-editor",
            "base_revision": base,
            "operation": {
                "kind": "subtitle",
                "subtitle_id": "sub-open",
                "box": [170, 1520, 740, 145],
            },
        },
    )
    assert rebased["current"] == base + 2
    assert any("过期" in e["request"] for e in rebased["events"])
    require_failure(lambda: ws.action("repair", dict(patch, request_id="stale-target")))
    checks += [
        "同一请求重试无重复镜头或修订",
        "锁定收尾跨修订保留",
        "两份过期提案：独立轨重对齐、同轨冲突拒绝",
    ]
    product = dict(rebased["product"])
    product["facts"] = dict(product["facts"], end="栖序 · 折叠电脑支架标准款")
    updated = ws.action(
        "update_product",
        {
            "request_id": "new-card",
            "base_revision": rebased["current"],
            "product": product,
        },
    )
    assert updated["status"] == "awaiting_approval"
    assert updated["revisions"][-1]["timeline"]["variants"]["A"][-1] == end
    assert [c["id"] for c in updated["revisions"][-1]["changes"]] == ["sub-end"]
    current = updated["current"]
    ws.action("approve", {"revision": current, "note": "独立临时验收环境中的模拟确认"})
    ws.action("check_export", {"revision": current})
    withdrawn = ws.action("withdraw", {"asset_id": "STD-WIDE"})
    assert withdrawn["status"] == "needs_review"
    assert all(
        r["status"] == "needs_review" for r in withdrawn["revisions"] if r["id"] > 0
    )
    require_failure(lambda: ws.action("check_export", {"revision": current}))
    missing = ws.action("rerun", {})
    assert (
        missing["status"] == "needs_shoot"
        and "补拍标准款侧面折合动作，约 3 秒" in missing["shoot_list"]
    )
    checks += [
        "商品卡更新只重剪受影响字幕",
        "人工确认后可导出、素材撤回后所有引用版重审",
        "失去标准款镜头时生成具体补拍要求",
    ]
    return {
        "scope": "原创测试卡 / 规则模式 / 临时工作区",
        "checks": checks,
        "reviewed_revision": fixed["id"],
        "changed_subtitle": fixed["changes"][0]["id"],
        "media_metrics": metrics,
        "passed": True,
    }


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="cut-studio-") as folder:
        report = verify(Path(folder))
    encoded = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(encoded, encoding="utf8")
    print(encoded)
