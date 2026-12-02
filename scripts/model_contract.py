"""Offline transport contract for model mode. Runs the real index, renderer, review and ledger.

Run from the repository root:
    python scripts/model_contract.py --report runs/model-contract.json

Requests are intercepted in process. No credentials or network endpoint are used.
"""

from __future__ import annotations

import argparse
import base64
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import urllib.error
from pathlib import Path
from unittest.mock import patch

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from studio.model import ROLE_TOOLS, SYSTEM
from studio.workflow import Workspace

STAGES = ("index", "draft", "select", "review", "repair", "review")


def stage_for(results):
    for field, stage in (
        ("records", "index"),
        ("product", "draft"),
        ("candidates", "select"),
        ("allowed_boxes", "repair"),
        ("regions", "review"),
    ):
        if field in results:
            return stage
    raise AssertionError(f"Unexpected model tool result: {list(results)}")


class FixtureTransport:
    def __init__(self, architecture, parallel, fail_transport=False):
        self.architecture = architecture
        self.rendezvous = threading.Barrier(2) if parallel else None
        self.fail_transport = fail_transport
        self.calls = []
        self.lock = threading.Lock()

    def __call__(self, request, timeout):
        assert request.full_url == "http://contract.invalid/v1/chat/completions"
        assert request.get_header("Authorization") is None
        payload = json.loads(request.data)
        assert payload["model"] == "deterministic-contract-fixture"
        messages = payload["messages"]
        content = messages[-1]["content"]
        prompt = json.loads(content[0]["text"])
        results = prompt["工具结果"]
        stage = stage_for(results)
        role = {"index": "material", "review": "reviewer"}.get(stage, "director")
        assert SYSTEM[role] in messages[0]["content"]
        assert messages[0]["content"].startswith("你负责整条") == (
            self.architecture == "single"
        )
        assert prompt["本阶段工具"] == list(ROLE_TOOLS[role])
        history = [
            json.loads(m["content"])["_fixture_stage"]
            for m in messages[1:-1]
            if m["role"] == "assistant"
        ]
        images = [
            entry["image_url"]["url"]
            for entry in content
            if entry["type"] == "image_url"
        ]
        assert len(images) == len(prompt["有序画面"])
        for image_url in images:
            prefix, data = image_url.split(",", 1)
            assert prefix == "data:image/jpeg;base64"
            with Image.open(io.BytesIO(base64.b64decode(data, validate=True))) as image:
                assert image.format == "JPEG" and min(image.size) > 0
                image.load()

        if stage == "index":
            assert len(images) == 15 and all(
                "source frame" in s for s in prompt["有序画面"]
            )
            reply = {
                "shots": [
                    {
                        "asset_id": record["id"],
                        "kind": sh["kind"],
                        "start": sh["start"],
                        "visible": True,
                        "observation": "测试替身采用原创卡已知标注。",
                    }
                    for record in results["records"]
                    for sh in record["shots"]
                ]
            }
        elif stage == "draft":
            assert not images
            reply = {
                "storyboard": ["全景或折合特写", "折起", "装包", "收尾"],
                "questions": ["确认型号和裁切权限"],
            }
        elif stage == "select":
            assert not images and all(
                choice["asset_id"] != "PRO-MACRO"
                for choices in results["candidates"].values()
                for choice in choices
            )
            reply = {
                "choices": {label: 0 for label in results["candidates"]},
                "reason": "已确认型号和动作证据。",
            }
        elif stage == "repair":
            assert not images and set(results["allowed_boxes"]) == {"sub-fold"}
            reply = {"positions": {"sub-fold": 0}}
        else:
            assert len(images) == 32
            assert sum("独立动作裁切" in entry for entry in prompt["有序画面"]) == 8
            assert results["metrics"]["passed"] and len(results["regions"]) == 8
            reply = {"issues": results["rule_issues"]}

        with self.lock:
            self.calls.append(
                {
                    "stage": stage,
                    "role": role,
                    "prior_stages": history,
                    "jpeg_count": len(images),
                    "tools": prompt["本阶段工具"],
                }
            )
        if self.rendezvous and stage in ("draft", "index"):
            # Both first-stage model requests must be live simultaneously in the three-agent branch.
            self.rendezvous.wait(timeout=45)
        if self.fail_transport:
            raise urllib.error.URLError("injected contract-test interruption")
        reply["_fixture_stage"] = stage
        response = {
            "choices": [
                {"message": {"content": json.dumps(reply, ensure_ascii=False)}}
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 20},
        }
        return io.BytesIO(json.dumps(response).encode())


def exercise(root, architecture, budget=6, fail_transport=False):
    root.mkdir()
    shutil.copytree(ROOT / "assets", root / "assets")
    ws = Workspace(root)
    fixture = FixtureTransport(
        architecture, parallel=(architecture == "three"), fail_transport=fail_transport
    )
    env = {
        "CCS_BASE_URL": "http://contract.invalid/v1",
        "CCS_MODEL": "deterministic-contract-fixture",
        "CCS_API_KEY": "",
        "CCS_CALL_BUDGET": str(budget),
        "CCS_INPUT_USD_PER_M": "1",
        "CCS_OUTPUT_USD_PER_M": "2",
    }
    error = None
    with (
        patch.dict(os.environ, env),
        patch("studio.model.urllib.request.urlopen", side_effect=fixture),
    ):
        try:
            ws.demo(mode="model", architecture=architecture)
        except ValueError as exc:
            error = str(exc)
    state = ws.state()
    calls = fixture.calls
    usage = state["usage"]
    history = state["model_history"]
    assert usage["calls"] == len(calls)
    attempts = [ev for ev in state["events"] if ev["request"] == "调用视觉模型"]
    assert len(attempts) == len(calls)
    for trace in history:
        assert trace["model"] == "deterministic-contract-fixture"
        assert (
            len(trace["messages"]) == 2 and trace["messages"][1]["role"] == "assistant"
        )
        assert "工具结果" in trace["messages"][0]["content"]
        assert "base64," not in json.dumps(trace, ensure_ascii=False)
        assert trace["tools"] == list(ROLE_TOOLS[trace["role"]])
    result = {
        "architecture": architecture,
        "budget": budget,
        "calls": calls,
        "status": state["status"],
        "completed_traces": len(history),
        "usage_using_simulated_prices": usage,
    }
    if fail_transport:
        assert error and "视觉模型请求失败" in error
        assert state["status"] == "needs_editor" and len(calls) == 1 and not history
        assert usage["input_tokens"] is None and usage["cost_usd"] is None
        return dict(result, injected_failure="transport", persisted_error=error)
    if budget < 6:
        assert error and "预算已用完" in error
        assert (
            state["status"] == "needs_editor"
            and len(calls) == budget
            and len(history) == budget
        )
        return dict(result, injected_failure="call_cap", persisted_error=error)

    if error:
        raise AssertionError(error)
    measured = [c["stage"] for c in calls]
    if architecture == "three":
        assert set(measured[:2]) == {"index", "draft"} and measured[2:] == list(
            STAGES[2:]
        )
        ordered = sorted(calls[:2], key=lambda c: c["stage"] != "index") + calls[2:]
    else:
        assert measured == list(STAGES)
        ordered = calls
    seen = []
    for row in ordered:
        prior = [s for s, r in seen if r == row["role"] or architecture == "single"]
        assert row["prior_stages"] == prior, (row, prior)
        seen.append((row["stage"], row["role"]))
    assert (
        len(history) == 6
        and usage["input_tokens"] == 600
        and usage["output_tokens"] == 120
    )
    assert abs(usage["cost_usd"] - 0.00084) < 1e-12
    assert (
        state["status"] == "awaiting_approval"
        and state["current"] == 2
        and state["rework_rounds"] == 1
    )
    _, failed, fixed = state["revisions"]
    assert {i["code"] for i in failed["issues"]} == {"subtitle_occlusion"}
    assert (
        fixed["review"]["passed"]
        and len(fixed["changes"]) == 1
        and fixed["changes"][0]["id"] == "sub-fold"
    )
    metrics = fixed["review"]["metrics"]
    assert (
        metrics["changed_opening_frames"] == 90
        and metrics["body_identical"]
        and metrics["audio_identical"]
    )
    return dict(
        result,
        actual_renders=4,
        body_frames_checked=metrics["body_frames"],
        changed_opening_frames=metrics["changed_opening_frames"],
        decoded_audio_identical=metrics["audio_identical"],
        rework_rounds=1,
        context_check="passed",
        shared_start_barrier=(architecture == "three"),
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--report", type=Path, help="Optional JSON report path")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="creative-cut-contract-") as tmp:
        directory = Path(tmp)
        results = [exercise(directory / arch, arch) for arch in ("single", "three")]
        failures = [
            exercise(directory / "low-cap", "single", budget=2),
            exercise(directory / "transport", "single", fail_transport=True),
        ]
    report = {
        "passed": True,
        "scope": "本地传输层测试替身；真实原片抽帧、MP4 编码、复核、修订、SQLite 日志。"
        "模型回答、token 数和单价均为模拟值；实际模型 API 花费为零。"
        "未测视觉模型准确率、实拍盲审及人工修改耗时。",
        "mode": "model",
        "model": "deterministic-contract-fixture",
        "cases": results,
        "failure_cases": failures,
        "actual_external_api_calls": 0,
    }
    formatted = json.dumps(report, ensure_ascii=False, indent=2) + "\n"
    if args.report:
        args.report.parent.mkdir(parents=True, exist_ok=True)
        args.report.write_text(formatted, encoding="utf8")
    print(formatted)


if __name__ == "__main__":
    main()
