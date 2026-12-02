"""Bounded, role-scoped adapter for an explicitly enabled vision endpoint."""

from __future__ import annotations

import base64
import json
import os
import threading
import urllib.error
import urllib.request
from pathlib import Path

ROLE_TOOLS = {
    "material": ("read_source_records", "sample_source_frames"),
    "director": ("read_brief", "request_candidates", "propose_timeline"),
    "reviewer": (
        "read_render_metrics",
        "sample_render",
        "inspect_action_crop",
        "request_repair",
    ),
}
SYSTEM = {
    "material": "你是素材员。只用可信记录确定型号、权限与商品事实。从所给视频帧观察动作清晰度。画面证据不足时明确返回 false。",
    "director": "你是编导。依照简报提出方案并从工具给出的已验证候选中选用准确时间码。没有支持时列出具体补拍建议。",
    "reviewer": "你是独立审片员。查看实际成片时间码的抽帧、独立裁切和来源记录。定位遮挡与动作不一致。不能用画面猜测型号或授权。",
}


class ModelSession:
    def __init__(
        self, architecture, history=(), used_calls=0, on_attempt=None, on_complete=None
    ):
        self.on_attempt = on_attempt
        self.on_complete = on_complete
        self.model = os.environ.get("CCS_MODEL", "")
        if not self.model:
            raise ValueError("模型模式需要设置 CCS_MODEL 及可访问的视觉模型端点。")
        self.endpoint = os.getenv("CCS_BASE_URL", "https://api.openai.com/v1").rstrip(
            "/"
        )
        self.architecture = architecture
        self.histories = {}
        self.calls = used_calls
        self.budget = int(os.getenv("CCS_CALL_BUDGET", "6"))
        self.lock = threading.Lock()
        for item in history:
            key = self._key(item["role"])
            self.histories.setdefault(key, []).extend(item.get("messages", []))

    def _key(self, role):
        return "single" if self.architecture == "single" else role

    def ask(self, role, instruction, tool_results, images=()):
        key = self._key(role)
        with self.lock:
            if self.calls >= self.budget:
                raise ValueError("模型调用预算已用完，交给剪辑师复核。")
            self.calls += 1
            history = list(self.histories.get(key, []))
        image_labels = [label for label, _ in images]
        prompt = json.dumps(
            {
                "任务": instruction,
                "本阶段工具": ROLE_TOOLS[role],
                "工具结果": tool_results,
                "有序画面": image_labels,
            },
            ensure_ascii=False,
        )
        content = [{"type": "text", "text": prompt}]
        for _, path in images:
            data = base64.b64encode(Path(path).read_bytes()).decode("ascii")
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/jpeg;base64," + data},
                }
            )
        system = (
            SYSTEM[role]
            if self.architecture == "three"
            else "你负责整条素材索引、编导与审片流程。当前阶段：" + SYSTEM[role]
        )
        payload = {
            "model": self.model,
            "messages": [
                {"role": "system", "content": system + " 仅返回请求的 JSON 对象。"}
            ]
            + history
            + [{"role": "user", "content": content}],
            "max_tokens": int(os.getenv("CCS_MAX_TOKENS", "1000")),
        }
        headers = {"Content-Type": "application/json"}
        if os.getenv("CCS_API_KEY"):
            headers["Authorization"] = "Bearer " + os.environ["CCS_API_KEY"]
        req = urllib.request.Request(
            self.endpoint + "/chat/completions",
            data=json.dumps(payload).encode(),
            headers=headers,
        )
        with self.lock:
            if self.on_attempt:
                self.on_attempt(role, instruction, image_labels)
        try:
            with urllib.request.urlopen(req, timeout=120) as response:
                result = json.load(response)
        except (OSError, urllib.error.URLError) as exc:
            raise ValueError(
                "视觉模型请求失败，请检查模型名、端点、密钥与联网权限：" + str(exc)
            ) from exc
        answer = result["choices"][0]["message"]["content"].strip()
        if answer.startswith("```"):
            answer = answer.split("\n", 1)[-1].rsplit("```", 1)[0].strip()
        decoded = json.loads(answer)
        if not isinstance(decoded, dict):
            raise ValueError("模型输出需要为 JSON 对象。")
        messages = [
            {"role": "user", "content": prompt},
            {"role": "assistant", "content": answer},
        ]
        with self.lock:
            self.histories.setdefault(key, []).extend(messages)
        tokens = result.get("usage", {})
        cost = None
        if (
            "CCS_INPUT_USD_PER_M" in os.environ
            and "CCS_OUTPUT_USD_PER_M" in os.environ
            and "prompt_tokens" in tokens
            and "completion_tokens" in tokens
        ):
            cost = (
                tokens["prompt_tokens"] * float(os.environ["CCS_INPUT_USD_PER_M"])
                + tokens["completion_tokens"]
                * float(os.environ["CCS_OUTPUT_USD_PER_M"])
            ) / 1e6
        trace = {
            "role": role,
            "model": self.model,
            "tools": ROLE_TOOLS[role],
            "images": image_labels,
            "messages": messages,
            "input_tokens": tokens.get("prompt_tokens"),
            "output_tokens": tokens.get("completion_tokens"),
            "cost_usd": cost,
        }
        with self.lock:
            if self.on_complete:
                self.on_complete(trace)
        return decoded, trace
