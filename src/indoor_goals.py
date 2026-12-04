"""Identify on-field goal events in PLP protocols, independently of any recording."""
from collections import Counter
import re


def scheduled_fixture(match):
    return match.get("sid") in {"144", "orlik-2026"} or (
        match.get("date", "") >= "2026-12-03" and match.get("season", "").casefold().startswith("hala ")
    )


def tracked_fixture(match):
    return bool(match.get("videos")) or scheduled_fixture(match)


def goal_key(row):
    return (str(row["match_id"]), row.get("side", "bosch"), str(row["player_id"]),
            str(row["minute"]), row.get("occurrence", 1))


def goal_identity(row):
    match_id, side, player_id, minute, occurrence = goal_key(row)
    result = dict(match_id=match_id, side=side, player_id=player_id, minute=minute)
    if occurrence != 1:
        result["occurrence"] = occurrence
    return result


def events(match):
    protocol = match.get("goal_protocol") or {}
    if not protocol.get("verified"):
        return []
    halftime = re.fullmatch(r"(\d+):(\d+)", str(match.get("halftime", "")))
    goals = []
    for side, field, own_field, score, half_index in (
        ("bosch", "scorers", "opponent_own_goal_scorers", "gf", 1),
        ("opponent", "opponent_scorers", "own_goals_conceded_scorers", "ga", 2),
    ):
        team = []
        counts = Counter()
        for group in (field, own_field):
            for scorer in protocol.get(group, []):
                unknown = side == "opponent" and scorer.get("minute_uncertain") and match.get(score) == 1
                if scorer.get("minute_uncertain") and not unknown:
                    continue
                for value in (["?"] if unknown else scorer.get("minutes", [])):
                    minute = str(value)
                    if not unknown and not re.fullmatch(r"\d+(?:\+\d+)?", minute):
                        continue
                    player = str(scorer["player_id"])
                    counts[player, minute] += 1
                    team.append(dict(match_id=str(match["id"]), side=side, player_id=player,
                                     name=scorer["name"], minute=minute, occurrence=counts[player, minute],
                                     own_goal=group == own_field, half=None))
        ordered = sorted(team, key=lambda g: tuple(map(int, g["minute"].split("+"))) if g["minute"] != "?" else (999,))
        if halftime and len(team) == match.get(score):
            cut = int(halftime[half_index])
            if cut <= len(team):
                for i, g in enumerate(ordered):
                    if 0 < cut < len(team) and ordered[cut-1]["minute"] == g["minute"] == ordered[cut]["minute"]:
                        continue
                    g["half"] = "I połowa" if i < cut else "II połowa"
        goals.extend(team)
    return goals


def covers(goal, video):
    segment = video.get("segment")
    return (video.get("match_id") == goal["match_id"] and
            (segment not in {"I połowa", "II połowa"} or not goal["half"] or goal["half"] == segment))
