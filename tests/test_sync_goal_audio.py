import copy
import json
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from sync_goal_audio import match_windows, sync
from video_goal_evidence import aligned_goal_time, preferred_goal_recordings, validate


class GoalAudioTests(unittest.TestCase):
    def setUp(self):
        self.db = json.loads((ROOT / "docs/assets/data.json").read_text(encoding="utf-8"))
        rows = json.loads((ROOT / "data/video_goal_evidence.json").read_text(encoding="utf-8"))["entries"]
        self.ref = dict(next(r for r in rows if r["video_id"] == "kVvQ0W43l9s" and r["minute"] == "13"),
                        preferred_segment="I połowa")
        self.source = {"entries": [self.ref]}
        rng = np.random.default_rng(42)
        # A second microphone captures the same play with independent background noise.
        original = rng.normal(size=(22000, 4)).astype("float32")
        self.reference = original
        self.target = original[19000:].copy() + rng.normal(size=(3000, 4)).astype("float32")
        self.channels = {v["channel"]: "test" for v in self.db["videos"]}

    def features(self, video_id, _channel):
        return self.reference if video_id == self.ref["video_id"] else self.target

    def test_promotes_correct_half_once_and_retains_reference(self):
        entry, = sync(self.db, self.source, self.channels, self.features)
        self.assertEqual(entry["timestamp_seconds"], 72)
        self.assertEqual(entry["video_id"], "lW2UREEXQW0")
        self.source["entries"].append(entry)
        goal, = preferred_goal_recordings(validate(self.db, self.source))
        self.assertEqual(goal["url"], "https://www.youtube.com/watch?v=lW2UREEXQW0&t=72s")
        self.assertIn("kVvQ0W43l9s&t=1022s", goal["fallbacks"][0]["url"])
        self.assertEqual(sync(self.db, self.source, self.channels, self.fail), [])
        broken = copy.deepcopy(self.source)
        broken["entries"][1]["audio_alignment"]["reference_seconds"] += 1
        with self.assertRaisesRegex(ValueError, "reviewed source"):
            validate(self.db, broken)

    def test_missing_half_does_not_download_audio(self):
        self.db["videos"] = [v for v in self.db["videos"] if v["id"] != "lW2UREEXQW0"]
        self.assertEqual(sync(self.db, self.source, self.channels, self.fail), [])

    def test_download_errors_keep_request_pending(self):
        def unavailable(*_):
            raise OSError("Temporary download failure")
        self.assertEqual(sync(self.db, self.source, self.channels, unavailable), [])
        self.assertEqual(len(self.source["entries"]), 1)

    def test_rejects_repeated_silent_and_conflicting_audio(self):
        for ambiguous in (np.tile(self.target, (2, 1)), np.zeros_like(self.target), self.target[::-1]):
            self.assertIsNone(aligned_goal_time(match_windows(self.reference, ambiguous, 1022)))
        windows = match_windows(self.reference, self.target, 1022)
        windows[-1]["target_start"] += 7
        self.assertIsNone(aligned_goal_time(windows))
