import json
import copy
import tempfile
from unittest.mock import patch
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

import build_portal
from sync_public_player_careers import canonicalize_cached_careers

class PublicCareerCompletenessTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        build_portal.main()
        cls.database = json.loads((ROOT / "docs/assets/data.json").read_text(encoding="utf-8"))
        cls.snapshot = json.loads((ROOT / "data/player_html_career_snapshot.json").read_text(encoding="utf-8"))

    def test_moskal_html_profile_includes_cups_and_current_totals(self):
        player = next(p for p in self.database["players"] if str(p["id"]) == "1960")
        career = player["career_totals"]
        published = self.snapshot["players"]["1960"]["totals"]
        # Preserve the historical baseline while allowing new games and assists.
        for stat, minimum in (("apps", 139), ("goals", 31), ("assists", 41)):
            self.assertGreaterEqual(published[stat], minimum)
            self.assertEqual(career[stat], published[stat])
        self.assertEqual(career["source_url"], "https://podlaskaliga.pl/zawodnik/moskal-pawel/")
        self.assertTrue(any(r["name"] == "2021 - Superpuchar" and r["apps"] == 3 for r in career["public_season_rows"]))
        self.assertTrue(any(r["name"] == "Superpuchar 2023" and r["apps"] == 2 for r in career["public_season_rows"]))

    def test_all_public_profile_sums_reconcile_to_season_rows(self):
        current = {str(p["id"]): p for p in self.database["players"]}
        canonical_snapshot = canonicalize_cached_careers(self.snapshot["players"], self.database["players"])
        self.assertNotIn("new-kakareko-kamil", canonical_snapshot)
        for player_id, source in canonical_snapshot.items():
            with self.subTest(player_id=player_id):
                career = current[player_id]["career_totals"]
                self.assertEqual(career["source_url"], source["source_url"])
                for stat in ("apps", "goals", "assists", "motm", "yellow", "red"):
                    if player_id == "7284":
                        self.assertGreaterEqual(career[stat], source["totals"][stat])
                    else:
                        additions=career.get("source_adjustments") or []
                        self.assertTrue(all(r.get("source_url", "").startswith("https://podlaskaliga.pl/wydarzenie/") for r in additions))
                        self.assertEqual(career[stat], source["totals"][stat]+sum(r[stat] for r in additions))
                    self.assertEqual(sum(r[stat] for r in career["public_season_rows"]), source["totals"][stat])

    def test_bosch_specific_stats_are_never_overwritten_by_whole_career(self):
        player = next(p for p in self.database["players"] if str(p["id"]) == "1960")
        expected = sum(r["apps"] for r in player["season_history"])
        self.assertGreaterEqual(expected, 109)
        self.assertEqual(player["apps"], expected)
        self.assertEqual(player["bosch_totals"]["apps"], expected)
        self.assertGreater(player["career_totals"]["apps"], player["apps"])

    def test_zero_league_member_has_independently_proven_cup_appearance(self):
        player=next(p for p in self.database["players"] if p["id"]=="12288")
        self.assertEqual(player["season_stats"]["144"]["apps"],0)
        self.assertEqual(player["season_stats"]["145"]["apps"],1)
        self.assertEqual(player["apps"],1)
        self.assertEqual(player["career_totals"]["apps"],1)
        self.assertEqual(self.snapshot["players"]["12288"]["totals"]["apps"],0)
        raw=json.loads((ROOT / "data/source-evidence/event-12363.json").read_text("utf-8"))
        self.assertEqual(raw["performance"]["6951"]["12288"]["status"],"lineup")

    def test_all_eleven_reconstructions_reconcile_without_changing_league_archive(self):
        recovered = [p for p in self.database["players"] if (p.get("career_totals") or {}).get("reconstructed")]
        self.assertEqual(len(recovered), 11)
        self.assertEqual(sum(p["career_totals"]["apps"] for p in recovered), 79)
        for player in recovered:
            career = player["career_totals"]
            for field in ("apps", "goals", "assists", "motm", "yellow", "red"):
                self.assertEqual(career[field], player[field])
                self.assertEqual(career[field], player["season_coverage"]["by_season"][field])
            self.assertEqual(career["scope_confirmation"]["source_type"], "user_confirmation")
            self.assertTrue(all(url.startswith("https://podlaskaliga.pl/wydarzenie/") for url in career["source_urls"]))
        historical = [m for m in self.database["matches"] if m["date"] <= "2026-10-17"]
        self.assertEqual(len(historical), 113)
        self.assertEqual(sum(len(m["player_performance"]) for m in historical), 988)

    def test_golab_eski_red_is_allocated_without_raising_legacy_totals(self):
        player=next(p for p in self.database["players"] if p["id"]=="7270")
        raw=json.loads((ROOT / "data/source-evidence/event-10790.json").read_text("utf-8"))
        self.assertEqual(raw["performance"]["6951"]["7270"]["redcards"],"1 (24')")
        self.assertEqual((player["apps"],player["yellow"],player["red"]),(13,4,1))
        self.assertEqual(player["season_stats"]["140"]["red"],1)
        self.assertEqual(player["season_coverage"]["unassigned"]["red"],0)
        self.assertEqual(player["season_coverage"]["unassigned"]["apps"],0)
        self.assertEqual(player["season_coverage"]["unassigned"]["yellow"],0)
        self.assertTrue(player["career_totals"]["reconstructed"])
        self.assertEqual(player["career_totals"]["apps"], 13)

    def test_missing_club_scope_confirmation_preserves_protocol_minima(self):
        original = build_portal.load
        def load(name, default=None):
            return {} if name == "source-evidence/bosch-only-career-scope-20261019.json" else original(name, default)
        with tempfile.TemporaryDirectory() as folder:
            output = Path(folder) / "data.json"
            with patch.object(build_portal, "load", side_effect=load), patch.object(build_portal, "OUTPUT", output):
                build_portal.main()
            players = json.loads(output.read_text("utf-8"))["players"]
            for player in players:
                if player.get("public_protocol_review"):
                    self.assertIsNone(player["career_totals"])
                    self.assertFalse(player["public_protocol_review"]["whole_career_verified"])

    def test_future_html_cup_update_does_not_double_count_protocol_supplement(self):
        original=build_portal.load
        snapshot=copy.deepcopy(self.snapshot)
        snapshot["players"]["12288"]["season_rows"].append({"name":"2025 - Superpuchar", "apps":1,"goals":0,"assists":0,"motm":0,"yellow":0,"red":0})
        snapshot["players"]["12288"]["totals"]["apps"]=1
        def load(name, default=None):
            return snapshot if name=="player_html_career_snapshot.json" else original(name,default)
        with tempfile.TemporaryDirectory() as folder:
            output=Path(folder)/"data.json"
            with patch.object(build_portal,"load",side_effect=load),patch.object(build_portal,"OUTPUT",output):
                build_portal.main()
            player=next(p for p in json.loads(output.read_text("utf-8"))["players"] if p["id"]=="12288")
            self.assertEqual(player["career_totals"]["apps"],1)
            self.assertFalse(player["career_totals"].get("source_adjustments"))

if __name__ == "__main__":
    unittest.main()
