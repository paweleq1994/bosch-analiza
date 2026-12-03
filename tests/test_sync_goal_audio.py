import copy
import json
from pathlib import Path
import sys
import unittest

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
from goal_upload_review import update_reviews
from sync_goal_audio import match_windows, reviewed_time, sync
from video_goal_evidence import aligned_goal_time, chapter_time, preferred_goal_recordings, validate


class GoalAudioTests(unittest.TestCase):
    def setUp(self):
        self.db = json.loads((ROOT / "docs/assets/data.json").read_text(encoding="utf-8"))
        # Fix the test fixture at the first upload even after the second half goes live.
        self.db["matches"] = [m for m in self.db["matches"] if m["id"] == "13969"]
        self.db["videos"] = [v for v in self.db["videos"] if v["id"] in {"kVvQ0W43l9s", "lW2UREEXQW0"}]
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

    def test_exact_author_timecode_works_without_access_to_audio(self):
        def feed(_channel):
            return {"lW2UREEXQW0": {"description": "00:00 Początek\n12:26 Gol Jakub Dudko 13′"}}
        cue, = sync(self.db, self.source, self.channels, self.fail, feed)
        self.assertEqual((cue["timestamp_seconds"], cue["verification_source"]), (746, "official_youtube_chapter"))
        self.source["entries"].append(cue)
        goal, = preferred_goal_recordings(validate(self.db, self.source))
        self.assertEqual(goal["fallbacks"][0]["url"], "https://www.youtube.com/watch?v=kVvQ0W43l9s&t=1022s")
        for line in ("12:26 Prawie gol Dudko 13′", "12:26 Gol inny 13′", "12:26 Gol Dudko 21′",
                     "Gol Dudko 13′", "12:26 Gol Dudko", "12:77 Gol Dudko 13′"):
            self.assertIsNone(chapter_time(line, "Jakub Dudko", "13"))

    def test_manual_workflow_time_requires_correct_half_and_valid_time(self):
        cue, = reviewed_time(self.db, self.source, "lW2UREEXQW0 12:25", "reviewer")
        self.assertEqual((cue["video_id"], cue["timestamp_seconds"]), ("lW2UREEXQW0", 745))
        self.source["entries"].append(cue)
        self.assertEqual(reviewed_time(self.db, self.source, "lW2UREEXQW0 12:25", "reviewer"), [])
        for bad in ("kVvQ0W43l9s 00:01", "lW2UREEXQW0 99:00", "lW2UREEXQW0 12:88"):
            with self.assertRaises(ValueError):
                reviewed_time(self.db, self.source, bad, "reviewer")

    def test_one_github_issue_only_after_upload_then_close_after_verification(self):
        items = []
        writes = []
        def issue(action, *args):
            if action == "list":
                return json.dumps(items)
            writes.append(action)
            if action == "create":
                items.append({"title": args[1], "body": args[3], "number": 7, "state": "OPEN",
                              "author": {"login": "github-actions[bot]"}})
            elif action == "close":
                items[0]["state"] = "CLOSED"
        ref = dict(self.ref, preferred_segment="II połowa", minute="21", timestamp_seconds=1652)
        source = {"entries": [ref]}
        update_reviews(self.db, source, self.fail)
        half = next(v for v in self.db["videos"] if v["id"] == "lW2UREEXQW0")
        second = dict(half, id="123456789ab", title=half["title"].replace("I POŁOWA", "II POŁOWA"),
                      segment="II połowa", match_id=None, status="needs_review")
        self.db["videos"].append(second)
        update_reviews(self.db, source, issue)
        update_reviews(self.db, source, issue)
        self.assertIn("kVvQ0W43l9s&t=1652s", items[0]["body"])
        self.assertIn(second["id"], items[0]["body"])
        bindings = {}
        source["entries"] += reviewed_time(self.db, source, "123456789ab 01:17", "maintainer", bindings)
        self.assertEqual(bindings[second["id"]]["match_id"], "13969")
        update_reviews(self.db, source, issue)
        update_reviews(self.db, source, issue)
        self.assertEqual(writes, ["create", "close"])
