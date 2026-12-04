import copy
import json
from pathlib import Path
import sys
import unittest

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from goal_upload_review import update_reviews
from indoor_goals import events, goal_key
from sync_goal_audio import sync, reviewed_time
from sync_new_goal_protocols import verified_protocol
from sync_videos import match_video
from video_goal_evidence import validate, preferred_goal_recordings


class IndoorGoalWorkflow(unittest.TestCase):
    def setUp(self):
        self.m = dict(id="20000", event_id="20000", date="2026-12-05", sid="150", season="Hala 2026/2027",
                      opponent="Hanbud", match="Bosch Service Tech-Car vs Hanbud", gf=2, ga=1, halftime="1:0",
                      event_link="https://podlaskaliga.pl/wydarzenie/bosch-vs-hanbud/")
        self.m["goal_protocol"] = dict(verified=True, source_url=self.m["event_link"], scorers=[
            dict(player_id="7", name="Rogon Damian", minutes=["5", "20"])], opponent_scorers=[
            dict(player_id="8", name="Jakub Dudko", minutes=["25"])])
        self.plp = dict(id="PLP00000001", match_id="20000", channel="Podlaska Liga Piłkarska", segment="",
                        title="Bosch Service Tech-Car vs. Hanbud", date="2026-12-06",
                        goal_timecodes=["05:30 Gol Damian Rogon 5′", "22:47 Gol Rogon 20′", "28:56 Gol Dudko 25′"])
        self.marta = dict(id="Marta000002", match_id="20000", channel="Marta Wnuszynska", segment="II połowa",
                          goal_timecodes=["01:42 Gol Damian Rogon 20′", "06:53 Gol Dudko 25′"])
        self.ids = {v["channel"]: rank for rank,v in enumerate([self.plp,self.marta])}
        self.db = dict(matches=[self.m], videos=[self.plp])
        self.source = {"entries":[]}

    def run_sync(self, features=None):
        def blocked(*_):
            raise OSError("temporarily unavailable")
        rows = sync(self.db, self.source, self.ids, features or blocked)
        self.source["entries"].extend(rows)
        return preferred_goal_recordings(validate(self.db, self.source))

    def test_plp_first_then_marta_both_sides_with_different_clocks(self):
        self.assertEqual(len(self.run_sync()), 3)
        self.db["videos"].append(self.marta)
        cues = {c["minute"]:c for c in self.run_sync()}
        self.assertEqual(cues["5"]["video_id"], self.plp["id"])
        for minute, target, original in [("20",102,1367),("25",413,1736)]:
            self.assertEqual((cues[minute]["timestamp_seconds"],cues[minute]["video_id"]),(target,self.marta["id"]))
            self.assertTrue(cues[minute]["fallbacks"][0]["url"].endswith(f"={self.plp['id']}&t={original}s"))
        saved = copy.deepcopy(self.source)
        self.run_sync(self.fail)
        self.assertEqual(self.source,saved)

    def test_historical_piotr_recording_is_preferred_over_league_stream(self):
        self.m.update(date="2023-08-05", sid="archiwum", season="Orlik 2023", videos=[self.plp])
        piotr = dict(self.marta, channel="Piotr Gołabeski", id="Piotr000001")
        self.db["videos"].append(piotr)
        self.ids[piotr["channel"]] = "piotr"
        cues = {cue["minute"]: cue for cue in self.run_sync()}
        self.assertEqual(cues["25"]["video_id"], piotr["id"])
        self.assertIn(self.plp["id"], cues["25"]["fallbacks"][0]["url"])
        self.db["videos"].append(self.marta)
        cues = {cue["minute"]: cue for cue in self.run_sync()}
        self.assertEqual(cues["25"]["video_id"], self.marta["id"])
        self.assertEqual([v["channel"] for v in cues["25"]["fallbacks"]],
                         [piotr["channel"], self.plp["channel"]])

    def test_lone_opponent_goal_without_official_minute_keeps_its_identity(self):
        rival = self.m["goal_protocol"]["opponent_scorers"][0]
        rival.update(minutes=[], minute_uncertain=True)
        goal, = [g for g in events(self.m) if g["side"] == "opponent"]
        self.assertEqual((goal["player_id"], goal["minute"], goal["half"]), ("8", "?", "II połowa"))
        cues = reviewed_time(self.db, self.source, self.plp["id"] + " 12:34 rywal 8 ?", "reviewer")
        self.assertEqual(validate(self.db, {"entries": cues})[0]["timestamp_seconds"], 754)
        self.m["ga"] = 2
        self.assertFalse(any(g["side"] == "opponent" for g in events(self.m)))

    def test_marta_first_then_plp_and_reverse_audio_alignment(self):
        self.db["videos"] = [self.marta]
        self.assertEqual(len(self.run_sync()), 2)
        self.db["videos"].append(self.plp)
        self.plp["goal_timecodes"] = []
        rng=np.random.default_rng(42)
        film=rng.normal(size=(12000,4)).astype("float32")
        half=film[1200:].copy()
        def features(vid, _channel):
            return film if vid == self.plp["id"] else half
        cues=self.run_sync(features)
        self.assertEqual({c["minute"] for c in cues},{"20","25"})
        for c in cues:
            self.assertTrue(c["fallbacks"][0]["url"].endswith(f"&t={c['timestamp_seconds']+60}s"))
        self.assertEqual(sum(r["verification_source"]=="matched_recording_audio" for r in self.source["entries"]),2)

    def test_repeated_goals_and_unverified_footage_do_not_share_links(self):
        self.m["goal_protocol"]["scorers"][0]["minutes"]=["20","20"]
        self.m["halftime"]="0:0"
        self.plp["goal_timecodes"]=["12:34 Gol Damian Rogon 20′"]
        self.assertEqual(self.run_sync(),[])
        for occurrence, stamp in [(1,"22:30"),(2,"23:10")]:
            value=f"{self.plp['id']} {stamp} bosch 7 20 {occurrence}"
            self.source["entries"]+=reviewed_time(self.db,self.source,value,"reviewer")
        cues=preferred_goal_recordings(validate(self.db,self.source))
        self.assertEqual(len(cues),2)
        self.assertNotEqual(cues[0]["url"],cues[1]["url"])
        self.assertNotEqual(goal_key(cues[0]),goal_key(cues[1]))
        with self.assertRaises(ValueError):
            reviewed_time(self.db,self.source,f"{self.plp['id']} 00:01 bosch 7 20 3","reviewer")

    def test_one_issue_per_fixture_updates_when_recordings_arrive_late(self):
        self.plp["goal_timecodes"]=[]
        history=[]
        items=[]
        def issue(action,*args):
            if action=="list":
                return json.dumps(items)
            history.append(action)
            if action=="create":
                items.append(dict(title=args[1],body=args[3],number=12,state="OPEN",author=dict(login="github-actions[bot]")))
            elif action=="edit":
                items[0]["body"]=args[-1]
            elif action=="close":
                items[0]["state"]="CLOSED"
            elif action=="reopen":
                items[0]["state"]="OPEN"
        update_reviews(self.db,self.source,issue)
        self.assertIn("rywal 8 25",items[0]["body"])
        self.assertIn("bosch 7 5",items[0]["body"])
        update_reviews(self.db,self.source,issue)
        for goal in events(self.m):
            side="bosch" if goal["side"]=="bosch" else "rywal"
            line=f"{self.plp['id']} {goal['minute']}:07 {side} {goal['player_id']} {goal['minute']}"
            self.source["entries"]+=reviewed_time(self.db,self.source,line,"moderator")
        update_reviews(self.db,self.source,issue)
        self.db["videos"].append(self.marta)
        update_reviews(self.db,self.source,issue)
        self.run_sync()
        update_reviews(self.db,self.source,issue)
        self.assertEqual(history,["create","close","reopen","edit","close"])

    def test_rival_protocol_both_own_goals_and_scoreless_plp_stream(self):
        e=dict(id=20000,date=self.m["date"],link=self.m["event_link"],teams=[6951,88],
               results={"6951":{"goals":2},"88":{"goals":1}},performance={
                   "6951":{"7":{"goals":"1 (5')","samobje":"1 (25')"}},
                   "88":{"8":{"goals":"0","samobje":"1 (20')"}}})
        profile=dict(name="Jakub Dudko",profile_url="https://podlaskaliga.pl/zawodnik/dudko-jakub/")
        audit=verified_protocol(self.m,e,{"7":dict(resolved_name="Damian Rogon")},lambda pid:profile)
        self.assertEqual(audit["opponent_scorers"],[])
        self.assertEqual(audit["opponent_own_goal_scorers"][0]["minutes"],["20"])
        self.m["goal_protocol"].update(scorers=[dict(player_id="7",name="Rogon Damian",minutes=["5"])],opponent_scorers=[],
            opponent_own_goal_scorers=audit["opponent_own_goal_scorers"],own_goals_conceded_scorers=audit["bosch_own_goal_scorers"])
        self.plp["goal_timecodes"]=["01:08 Gol samobójczy Dudko 20′","02:12 Samobój Damian Rogon 25′"]
        self.assertEqual({(c["side"],c["minute"]) for c in self.run_sync()},{("bosch","20"),("opponent","25")})
        self.assertEqual(match_video(self.plp,[self.m]),self.m["id"])
        self.assertIsNone(match_video(self.plp,[self.m,dict(self.m,id="other")]))
        self.assertIsNone(match_video(dict(self.plp, date="2026-12-12"),[self.m]))
        e["performance"]["88"]["8"]["goals"]="1 (25')"
        with self.assertRaisesRegex(ValueError,"official result"):
            verified_protocol(self.m,e,{"7":dict(resolved_name="Damian Rogon")},lambda _:profile)

    def test_delayed_second_half_requires_a_unique_sibling_and_review(self):
        first = dict(self.marta, id="Marta000001", segment="I połowa", title="BOSCH 2:1 Hanbud | I POŁOWA")
        late = dict(self.marta, match_id=None, status="needs_review", date="2027-01-01",
                    title="BOSCH 2:1 Hanbud | II POŁOWA")
        self.db["videos"] += [first, late]
        bindings = {}
        cue, = reviewed_time(self.db,self.source,f"{late['id']} 02:11 bosch 7 20","reviewer",bindings)
        self.assertEqual(bindings[late["id"]]["match_id"], self.m["id"])
        self.assertEqual(validate(self.db,{"entries":[cue]})[0]["timestamp_seconds"],131)

    def test_walkover_and_outdoor_or_historical_fixtures_do_not_open_work(self):
        self.m.update(gf=3,ga=0,goal_protocol=dict(verified=True,scorers=[],administrative_goals=3,
                                                   source_url=self.m["event_link"]))
        for change in [{},{"season":"Orlik 2027"},{"season":"Hala 2024/2025","date":"2025-01-21"}]:
            self.m.update(change)
            self.assertEqual(self.run_sync(self.fail),[])
            def no_writes(action,*args):
                self.assertEqual(action,"list")
                return "[]"
            update_reviews(self.db,self.source,no_writes)
