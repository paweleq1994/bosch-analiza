import importlib.util
import sys
from pathlib import Path
import unittest
import json
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"src"))
spec=importlib.util.spec_from_file_location("vid",Path(__file__).resolve().parents[1]/"src/sync_videos.py")
mod=importlib.util.module_from_spec(spec);spec.loader.exec_module(mod)

class Videos(unittest.TestCase):
    def test_plp_summary_links_stream_with_round_and_season_in_title(self):
        fixture = {"id": "13972", "season": "Hala 2026/2027", "date": "2026-12-13",
                   "match": "Bosch Service Tech-Car vs WIARA PIASTA II",
                   "event_link": "https://podlaskaliga.pl/wydarzenie/bosch-service-tech-car-vs-wiara-piasta-ii-3/",
                   "summary_video_ids": ["9R8ynlq27dw"]}
        video = {"id": "9R8ynlq27dw", "channel": "Podlaska Liga Piłkarska", "date": fixture["date"],
                 "title": fixture["match"] + " | 4 kolejka | Hala 2026/2027 | VI edycja",
                 "status": "needs_review", "match_id": None}
        snapshot = {"videos": [video], "manual_bindings": {}}
        with patch.object(mod, "summary_broadcast") as fetch:
            result, count, warnings = mod.sync([], snapshot, {"matches": [fixture]}, None)
            fetch.assert_not_called()
        self.assertEqual((count, warnings), (0, []))
        mod.reconcile_recordings(result, [fixture])
        recording, = result["videos"]
        self.assertEqual((recording["match_id"], recording["segment"]), ("13972", "Transmisja PLP"))
        self.assertEqual(recording["verification_source"], fixture["event_link"])
        self.assertEqual(mod.match_video(video, [dict(fixture, summary_video_ids=[])]), "13972")
        self.assertIsNone(mod.match_video(dict(video, date="2026-11-01"), [fixture]))
        self.assertIsNone(mod.match_video(video, [dict(fixture, match=fixture["match"][:-3])]))
        self.assertIsNone(mod.match_video(video, [fixture, dict(fixture, id="duplicate")]))

    def test_summary_can_recover_stream_absent_from_feed_without_inventing_date(self):
        fixture = {"id": "42", "match": "Bosch vs Rywal", "date": "2026-12-13",
                   "event_link": "https://podlaskaliga.pl/wydarzenie/bosch-vs-rywal/",
                   "summary_video_ids": ["abcdefghijk"]}
        site = {"matches": [fixture]}
        info = {"author_name": "Podlaska Liga Piłkarska", "title": "Bosch vs Rywal | 4 kolejka"}
        with patch.object(mod, "urlopen") as request:
            request.return_value.__enter__.return_value.read.return_value = json.dumps(info)
            result, count, warnings = mod.sync([], {}, site, None)
        self.assertEqual((count, warnings), (1, []))
        mod.reconcile_recordings(result, [fixture])
        video, = result["videos"]
        self.assertEqual((video["match_id"], video["date"]), ("42", ""))
        self.assertEqual(video["url"], "https://www.youtube.com/watch?v=abcdefghijk")
        self.assertIsNone(mod.match_video(video, [dict(fixture, summary_video_ids=[])]))
        with patch.object(mod, "summary_broadcast") as fetch:
            mod.sync([], {"manual_bindings": {"abcdefghijk": {"status": "rejected"}}}, site, None)
            fetch.assert_not_called()

    def test_exact_upload_date_replaces_stale_auto_link_without_changing_reviewed_links(self):
        matches = [
            {"id": "old", "date": "2024-01-21", "opponent": "4Technology", "gf": 0, "ga": 2},
            {"id": "new", "date": "2026-11-29", "opponent": "4Technology", "gf": 0, "ga": 2},
        ]
        video = {"id": "example", "title": "4Technology 2:0 Bosch | 2nd half", "date": "2026-12-03",
                 "match_id": "old", "status": "matched_auto"}
        snapshot = {"videos": [video, {**video, "id": "reviewed"}], "manual_bindings": {"reviewed": {"match_id": "old"}}}
        mod.reconcile_recordings(snapshot, matches)
        self.assertEqual((video["match_id"], video["segment"]), ("new", "II połowa"))
        self.assertEqual(snapshot["videos"][1]["match_id"], "old")
        mod.reconcile_recordings(snapshot, matches[:1])
        self.assertEqual((video["match_id"], video["status"]), (None, "needs_review"))
        self.assertIsNone(mod.match_video({**video, "title": "Superpuchar Bosch 0:2 4Technology"}, matches))

    def test_public_archive_dates_are_normalized_and_newer_2026_films_are_present(self):
        site=json.loads((Path(__file__).resolve().parents[1]/"docs/assets/data.json").read_text("utf-8"))
        for video in site["videos"]:
            if video.get("date"):
                self.assertEqual(video["date"],mod.iso_date(video["date"]))
        self.assertGreaterEqual(sum(v.get("date", "").startswith("2026-") for v in site["videos"]),30)
    def test_existing_archive_metadata_is_refreshed_without_changing_binding(self):
        old={"videos":[{"id":"tllBiVSXg4o","title":"Known","date":"","match_id":"orlik26-14","status":"matched_manual"}],"manual_bindings":{"tllBiVSXg4o":{"match_id":"orlik26-14"}}}
        result, added, warnings=mod.sync([{"name":"Marta"}],old,{"videos":old["videos"],"matches":[]},lambda _: [{"id":"tllBiVSXg4o","date":"20261011"}])
        self.assertEqual(result["videos"][0]["date"],"2026-10-11")
        self.assertEqual(result["videos"][0]["match_id"],"orlik26-14")
        self.assertEqual(added,0)
        self.assertFalse(warnings)

    def test_marta_rss_still_discovers_upload_with_exact_date_when_archive_unavailable(self):
        src={"name":"Marta Wnuszynska","channel_id":"UC8oNVqlQRsmNBPHYFgJaQsw"}
        feed={"abcdefghijk":{"title":"4Technology 2:0 Bosch | II połowa","description":"","date":"2026-12-03"}}
        failed=SimpleNamespace(returncode=1,stderr="temporarily unavailable")
        with patch.object(mod,"channel_feed",return_value=feed), patch.object(mod.subprocess,"run",return_value=failed):
            video,=mod.list_channel(src)
        self.assertEqual((video["id"],video["date"],video["segment"]),("abcdefghijk","2026-12-03","II połowa"))

    def test_detail_metadata_failure_preserves_archive(self):
        previous={"videos":[{"id":"tllBiVSXg4o","date":"","match_id":"orlik26-14"}],"manual_bindings":{}}
        result,warnings=mod.refresh_metadata(previous,{},lambda _: (_ for _ in ()).throw(ValueError("No date")))
        self.assertEqual(result,previous)
        self.assertEqual(len(warnings),1)
        result,warnings=mod.refresh_metadata(previous,{},lambda _: {"date":"20261011","length_seconds":1190})
        self.assertEqual(result["videos"][0]["date"],"2026-10-11")
        self.assertEqual(result["videos"][0]["length_seconds"],1190)
        self.assertFalse(warnings)
    def setUp(self):
        self.matches=[
          {"id":"orlik26-1","sid":"orlik-2026","opponent":"IST Trade","gf":1,"ga":1},
          {"id":"orlik26-13","sid":"orlik-2026","opponent":"UNIBEP S.A.","gf":5,"ga":0},
          {"id":"orlik26-14","sid":"orlik-2026","opponent":"FC Progress Białystok","gf":4,"ga":1}]
    def test_actual_channel_titles(self):
        examples=[
          ("tllBiVSXg4o","FC PROGRESS BIAŁYSTOK 1:4 BOSCH SERVICE TECH-CAR | II POŁOWA","orlik26-14"),
          ("rJg795Aer3A","UNIBEP S.A. 0:5 BOSCH SERVICE TECH-CAR | II POŁOWA","orlik26-13"),
          ("gqBY10ItvgA","IST TRADE 1 - 1 BOSCH SERVICE TECH-CAR | II POŁOWA (ZOOM 200%)","orlik26-1")]
        for id,title,match_id in examples:
            with self.subTest(id=id):self.assertEqual(mod.match_video({"title":title},self.matches),match_id)
    def test_does_not_misidentify_old_match(self):
        self.assertIsNone(mod.match_video({"title":"Bosch Service Tech-Car 1:2 Progress"},self.matches))
    def test_sync_keeps_archive_and_matches(self):
        videos=[{"id":"tllBiVSXg4o","title":"FC PROGRESS BIAŁYSTOK 1:4 BOSCH SERVICE TECH-CAR | II POŁOWA"},
                {"id":"UvrBdNIANlM","title":"Bosch Service Tech-Car 3:2 FC Grubassy | II połowa"}]
        result,added,warnings=mod.sync([{"handle":"martawnuszynska9993","name":"Marta Wnuszynska"}],
            {"videos":[],"manual_bindings":{}},{"videos":[{"id":"UvrBdNIANlM"}],"matches":self.matches},
            lambda _:videos)
        self.assertEqual(added,1)
        self.assertEqual(result["videos"][0]["match_id"],"orlik26-14")
        self.assertEqual(result["videos"][0]["status"],"matched_auto")
        self.assertFalse(warnings)
    def test_youtube_outage_keeps_previous(self):
        prev={"videos":[{"id":"tllBiVSXg4o","match_id":"orlik26-14","status":"matched_auto"}],"manual_bindings":{}}
        new,added,warnings=mod.sync([{"handle":"martawnuszynska9993","name":"Marta Wnuszynska"}],
          prev,{"matches":self.matches,"videos":[]},
          lambda _: (_ for _ in ()).throw(RuntimeError("rate limit")))
        self.assertEqual(new,prev)
        self.assertEqual(added,0)
        self.assertEqual(len(warnings),1)
    def test_official_channel_reads_live_archive_by_verified_id_and_filters_other_teams(self):
        source={"name":"Podlaska Liga Piłkarska","channel_id":"UCd0p73Dp5Eya7c4tQ8EoLZA",
                "tab":"streams","title_contains":"Bosch"}
        payload={"entries":[{"id":"3A0-Z_98lKQ","title":"APTEL vs BOSCH SERVICE TECH-CAR"},
                            {"id":"35diG4RKe0M","title":"Turbo Podlasiak"}]}
        with patch.object(mod,"channel_feed",return_value={}), patch.object(mod.subprocess,"run",return_value=SimpleNamespace(returncode=0,stdout=json.dumps(payload))) as run:
            videos=mod.list_channel(source)
        self.assertEqual([v["id"] for v in videos],["3A0-Z_98lKQ"])
        self.assertEqual(run.call_args.args[0][-1],"https://www.youtube.com/channel/UCd0p73Dp5Eya7c4tQ8EoLZA/streams")
        self.assertIsNone(videos[0]["match_id"])
        self.assertEqual(videos[0]["status"],"needs_review")
if __name__=="__main__":unittest.main()
