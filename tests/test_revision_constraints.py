"""Regression coverage for A/B invariants, target-aware rebase and model accounting."""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from studio import planning
from studio.workflow import Workspace, empty


def fixture():
    root = Path(__file__).resolve().parents[1]
    pack = json.loads((root / "examples/demo-pack.json").read_text())
    for asset in pack["assets"]:
        large = asset["id"] == "STD-WIDE"
        asset.update(
            width=1620 if large else 1080,
            height=2880 if large else 1920,
            frames=max(s["end"] for s in asset["shots"]),
        )
    candidates, _ = planning.candidates(pack)
    timeline = planning.timeline(
        pack, {key: choices[0] for key, choices in candidates.items()}
    )
    return pack, timeline


class RevisionConstraints(unittest.TestCase):
    def test_manual_crop_cannot_escape_approved_window(self):
        pack, timeline = fixture()
        timeline["variants"]["B"][0]["crop"] = [260, 480, 1080, 1920]
        with self.assertRaisesRegex(ValueError, "已确认"):
            planning.audit(timeline, pack)

    def test_cannot_hide_opening_subtitle_in_one_arm(self):
        pack, timeline = fixture()
        timeline["subtitles"][0]["variants"] = ["A"]
        with self.assertRaisesRegex(ValueError, "共享"):
            planning.audit(timeline, pack)

    def test_edit_cannot_relax_shared_audio_or_video_ranges(self):
        pack, timeline = fixture()
        timeline["shared_ranges"][0]["start"] = 91
        with self.assertRaisesRegex(ValueError, "共享"):
            planning.audit(timeline, pack)

    def test_rebase_preserves_unrelated_locks_and_rejects_same_target(self):
        pack, timeline = fixture()
        revised = copy.deepcopy(timeline)
        revised["subtitles"][1]["box"][1] -= 100
        with tempfile.TemporaryDirectory() as directory:
            ws = Workspace(directory)
            s = dict(
                empty(),
                revisions=[
                    {"id": 1, "timeline": timeline},
                    {"id": 2, "timeline": revised},
                ],
                current=2,
                status="awaiting_approval",
                assets=pack["assets"],
            )
            ws._rebase(s, {"base_revision": 1}, ["bag"])
            with self.assertRaisesRegex(ValueError, "对齐"):
                ws._rebase(s, {"base_revision": 1}, ["sub-fold"])
            with self.assertRaisesRegex(ValueError, "对齐"):
                ws._act(s, "reject", {"base_revision": 1, "reason": "错过对应版本"})

    def test_failed_request_counts_attempt_and_keeps_unknown_cost(self):
        with (
            tempfile.TemporaryDirectory() as directory,
            patch.dict(os.environ, {"CCS_MODEL": "fake-vision"}),
        ):
            ws = Workspace(directory)
            s = dict(
                empty(),
                mode="model",
                architecture="three",
                model="fake-vision",
                model_history=[],
            )
            model = ws._model(s)
            with (
                patch("urllib.request.urlopen", side_effect=OSError("offline")),
                self.assertRaises(ValueError),
            ):
                model.ask("director", "返回分镜", {})
            self.assertEqual(s["usage"]["calls"], 1)
            self.assertIsNone(s["usage"]["cost_usd"])


if __name__ == "__main__":
    unittest.main()
