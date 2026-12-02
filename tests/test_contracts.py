import copy
import json
import tempfile
import unittest
from pathlib import Path

from studio import planning
from studio.evaluate import summarize

ROOT = Path(__file__).resolve().parents[1]


def demo_pack():
    pack = json.loads((ROOT / "examples/demo-pack.json").read_text())
    specs = {
        "STD-WIDE": (1620, 2880, 240),
        "PRO-MACRO": (1080, 1920, 90),
        "STD-BAG": (1080, 1920, 150),
        "STD-END": (1080, 1920, 90),
    }
    for asset in pack["assets"]:
        asset["width"], asset["height"], asset["frames"] = specs[asset["id"]]
    return pack


class TestPlanning(unittest.TestCase):
    def setUp(self):
        self.pack = demo_pack()
        self.matches, self.exclusions = planning.candidates(self.pack)
        self.timeline = planning.timeline(
            self.pack, {k: v[0] for k, v in self.matches.items()}
        )

    def test_recover_macro_from_wide_only_after_checks(self):
        self.assertEqual(self.matches["open-macro"][0]["asset_id"], "STD-WIDE")
        self.assertEqual(self.matches["open-macro"][0]["source_in"], 30)
        self.assertTrue(any(ex["asset_id"] == "PRO-MACRO" for ex in self.exclusions))
        planning.audit(self.timeline, self.pack)

    def test_removing_crop_forces_pickup(self):
        del self.pack["assets"][0]["shots"][0]["crop"]
        matches, _ = planning.candidates(self.pack)
        self.assertNotIn("open-macro", matches)
        self.assertEqual(
            planning.SHOOT["open-macro"], "补拍标准款侧面折合动作，约 3 秒"
        )

    def test_reject_wrong_sku_expiry_claims_and_low_resolution(self):
        for case in (
            "sku",
            "expiry",
            "fact",
            "pixels",
            "crop-right",
            "action-outside-crop",
        ):
            with self.subTest(case=case):
                t, pack = copy.deepcopy(self.timeline), copy.deepcopy(self.pack)
                if case == "sku":
                    t["variants"]["B"][0]["asset_id"] = "PRO-MACRO"
                elif case == "expiry":
                    pack["assets"][0]["valid_to"] = "2024-01-01"
                elif case == "fact":
                    t["subtitles"][1]["text"] = "承重 20 kg"
                elif case == "pixels":
                    t["variants"]["B"][0]["crop"] = [500, 800, 540, 960]
                elif case == "crop-right":
                    pack["assets"][0]["uses"].remove("crop")
                else:
                    pack["assets"][0]["shots"][0]["roi"] = [5, 5, 100, 100]
                with self.assertRaises(ValueError):
                    planning.audit(t, pack)


class TestBlindEvaluation(unittest.TestCase):
    def test_empty_rating_is_not_a_pass_or_zero_minutes(self):
        with tempfile.TemporaryDirectory() as temp:
            out = Path(temp)
            (out / "blind").mkdir()
            (out / "coordinator.json").write_text(
                json.dumps(
                    [
                        {
                            "architecture": "single",
                            "audit": {
                                "wrong_sku_clip_ids": [],
                                "unsupported_fact_cue_ids": [],
                            },
                            "blind_ids": ["alpha"],
                            "usage": {"calls": 3, "cost_usd": None},
                            "elapsed_sec": 1,
                        }
                    ]
                )
            )
            (out / "blind/ratings.csv").write_text(
                "blind_id,first_pass,editor_minutes,note\nalpha,,,\n"
            )
            result = summarize(out)["single"]
            self.assertIsNone(result["first_pass_count"])
            self.assertIsNone(result["editor_minutes_total"])
            self.assertIsNone(result["model_cost_usd"])
            (out / "blind/ratings.csv").write_text(
                "blind_id,first_pass,editor_minutes,note\nalpha,0,3.25,fix\n"
            )
            result = summarize(out)["single"]
            self.assertEqual(result["first_pass_count"], 0)
            self.assertEqual(result["editor_minutes_total"], 3.25)


if __name__ == "__main__":
    unittest.main()
