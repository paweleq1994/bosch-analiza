import importlib.util
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
spec = importlib.util.spec_from_file_location("sync_plp", Path(__file__).resolve().parents[1] / "src/sync_plp.py")
sync = importlib.util.module_from_spec(spec)
spec.loader.exec_module(sync)

def table(m,w,d,l,gf,ga,pts):
    return [{"title":{"rendered":"II Liga – Orlik 2026"},"slug":"ii-liga-orlik-2026","data":{"6951":{"pos":"2","pkt":str(pts),"m":str(m),"w":str(w),"r":str(d),"p":str(l),"g":str(gf),"s":str(ga)}}}]

def match(mid,day,gf,ga):
    return {"id":mid,"date":day,"title":{"rendered":"Bosch Service Tech-Car vs VESTA"},"teams":[6951,11],"results":{"6951":{"goals":str(gf)},"11":{"goals":str(ga)}},"performance":{"6951":{"123":{"status":"lineup","goals":str(gf),"assists":"0"}}}}

KNOWN=[{"id":"orlik-2026","name":"Orlik 2026"}]
LEGACY=[{"id":"orlik26-1","sid":"orlik-2026","date":"2026-04-19","opponent":"VESTA"}]

class SynchronizationTests(unittest.TestCase):
    def test_summary_contains_only_direct_youtube_video_ids(self):
        event = match(901, "2026-04-19", 2, 1)
        event["content"] = {"rendered": """
            <p><a href="https://youtube.com/live/9R8ynlq27dw?feature=share">Transmisja</a></p>
            <a href="https://www.youtube.com/watch?x=1&amp;v=9R8ynlq27dw">Powtórka</a>
            <a href="https://youtu.be/abcdefghijk?t=42">Skrót</a>
            <iframe src="https://www.youtube.com/embed/abcdefghijk"></iframe>
            <a href="https://youtube.com.example.org/live/XXXXXXXXXXX">Obcy adres</a>
            <a href="https://youtube.com/@abcdefghijk">Kanał</a>
            <a href="https://youtube.com/watch?v=not-an-id">Zły link</a>
        """}
        parsed = sync.parse_event(event, 234, "orlik-2026", "Orlik 2026", LEGACY, {})
        self.assertEqual(parsed["summary_video_ids"], ["9R8ynlq27dw", "abcdefghijk"])
        self.assertEqual(parsed["id"], "orlik26-1")

    def test_upcoming_game_is_listed_without_adding_points_or_player_appearances(self):
        played = match(901, "2026-11-15", 2, 1)
        upcoming = {**match(902, "2099-12-13T11:40:00", "", ""),
                    "link": "https://podlaskaliga.pl/wydarzenie/next/"}
        other = {**upcoming, "id": 903, "teams": [12, 11]}
        standings = table(1,1,0,0,2,1,3)
        standings[0]["title"]["rendered"] = "1. LIGA Hala’26/27"
        result, _, errors = sync.synchronize({"seasons":[150]}, lambda _: standings,
            lambda _: [played, upcoming, other], {}, [], [], {})
        self.assertFalse(errors)
        season = result["season_rows"][0]
        self.assertEqual((season["name"], season["matches"], season["points"]), ("Hala 2026/2027", 1, 3))
        self.assertEqual([(g["time"], g["url"]) for g in season["upcoming"]], [("11:40", upcoming["link"])])
        self.assertEqual(result["player_seasons"][0]["apps"], 1)

    def test_existing_season_receives_new_match_and_correction(self):
        old,valid,err=sync.synchronize({"seasons":[234]},lambda _:table(1,1,0,0,2,1,3),lambda _:[match(901,"2026-04-19",2,1)],{},KNOWN,LEGACY,{})
        self.assertEqual(len(valid),1)
        self.assertEqual(old["matches"][0]["id"],"orlik26-1")
        newer,valid,err=sync.synchronize({"seasons":[234]},lambda _:table(2,1,0,1,3,2,3),lambda _:[match(901,"2026-04-19",3,1),match(902,"2026-05-19",0,1)],old,KNOWN,LEGACY,{})
        self.assertEqual([x["gf"] for x in newer["matches"]],[3,0])
        self.assertEqual(newer["season_rows"][0]["matches"],2)
        self.assertEqual(newer["player_seasons"][0]["goals"],3)
        self.assertEqual(newer["matches"][0]["id"],"orlik26-1")
        self.assertFalse(err)
    def test_mismatch_retains_snapshot(self):
        previous,_,_=sync.synchronize({"seasons":[234]},lambda _:table(1,1,0,0,2,1,3),lambda _:[match(901,"2026-04-19",2,1)],{},KNOWN,LEGACY,{})
        after,valid,errors=sync.synchronize({"seasons":[234]},lambda _:table(2,2,0,0,5,2,6),lambda _:[match(901,"2026-04-19",2,1)],previous,KNOWN,LEGACY,{})
        self.assertEqual(previous,after)
        self.assertFalse(valid)
        self.assertTrue(errors)
    def test_future_fixture_not_scored(self):
        fixture=match(901,"2099-04-19","","")
        self.assertIsNone(sync.parse_event(fixture,234,"orlik-2026","Orlik 2026",LEGACY,{}))
    def test_short_season_aliases_preserve_canonical_ids(self):
        self.assertEqual(sync.season_key("2. LIGA – Orlik’26"), sync.season_key("Orlik 2026"))
        self.assertEqual(sync.season_key("Hala’25/26"), sync.season_key("Hala 2025/2026"))
        self.assertEqual(sync.season_id_for(148, "2. LIGA – Orlik’26", KNOWN), "orlik-2026")

    def test_replaces_old_duplicate_plp_season_snapshot(self):
        old = {
            "season_rows": [{"id": "148", "plp_id": "148", "name": "2. Liga – Orlik’26"}],
            "matches": [{"sid": "148", "plp_season_id": "148", "id": "901", "date": "2026-04-19"}],
            "player_seasons": [],
        }
        new, valid, errors = sync.synchronize({"seasons":[148]}, lambda _:table(1,1,0,0,2,1,3), lambda _:[match(901,"2026-04-19",2,1)], old, KNOWN, LEGACY,{})
        self.assertFalse(errors)
        self.assertEqual(len(new["season_rows"]), 1)
        self.assertEqual(new["season_rows"][0]["id"], "orlik-2026")
        self.assertEqual(new["matches"][0]["id"], "orlik26-1")

    def test_canonical_season_wins_over_old_plp_alias(self):
        known = [
            {"id": "orlik-2026", "name": "Orlik 2026"},
            {"id": "148", "plp_id": "148", "name": "2. LIGA – Orlik’26"},
        ]
        self.assertEqual(sync.season_id_for(148, "2. LIGA – Orlik’26", known), "orlik-2026")

    def test_repeat_is_idempotent(self):
        args=({"seasons":[234]},lambda _:table(1,1,0,0,2,1,3),lambda _:[match(901,"2026-04-19",2,1)])
        first,_,_=sync.synchronize(*args,{},KNOWN,LEGACY,{})
        again,_,_=sync.synchronize(*args,first,KNOWN,LEGACY,{})
        self.assertEqual(first,again)

if __name__=="__main__": unittest.main()
