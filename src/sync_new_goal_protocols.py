#!/usr/bin/env python3
"""Add only completely reconcilable new PLP goals to the historic match audit.

Existing verified records are immutable. Incomplete source reports remain
pending with explicit reasons rather than being silently counted as zero.
"""
from __future__ import annotations

import json
from functools import lru_cache
from html import unescape
from pathlib import Path
from indoor_goals import tracked_fixture
from resolve_match_player_identities import PlayerAnchorParser, fetch, verified_plp_url
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit
from urllib.request import Request, urlopen

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"
INDEX = DATA / "match_protocol_audit_index.json"
PENDING = DATA / "pending_goal_protocols.json"
BOSCH_ID = "6951"
SCORED_RE = re.compile(r"^\s*(\d+)(?:\s*\(([^)]*)\))?\s*$")
MINUTE_RE = re.compile(r"(\d+(?:\+\d+)?)['′]")
GOAL_KEYS = ("goals", "samobje")


def plp_url(url: str) -> bool:
    parsed = urlsplit(url)
    return (
        parsed.scheme == "https"
        and parsed.hostname == "podlaskaliga.pl"
        and parsed.path.startswith("/wydarzenie/")
    )


def parse_goals(value) -> tuple[int, list[str]]:
    if type(value) is int and value >= 0:
        return value, []

    if value is None or str(value).strip() == "":
        return 0, []

    found = SCORED_RE.fullmatch(str(value))
    if not found:
        raise ValueError(f"Unparseable goal value: {value}")

    count = int(found.group(1))
    minutes = MINUTE_RE.findall(found.group(2) or "")
    if len(minutes) > count:
        raise ValueError(f"Goal minute list exceeds goal total: {value}")

    return count, minutes


def get_event(event_id: str) -> dict:
    url = f"https://podlaskaliga.pl/wp-json/sportspress/v2/events/{event_id}"
    with urlopen(Request(url, headers={"User-Agent": "Bosch-Analiza-Audit/1.0"}), timeout=25) as reply:
        return json.load(reply)


@lru_cache(maxsize=256)
def rival_profile(player_id):
    profile = fetch(f"https://podlaskaliga.pl/wp-json/sportspress/v2/players/{player_id}", json_only=True)
    name = unescape((profile.get("title") or {}).get("rendered") or "").strip()
    url = profile.get("link") or ""
    if str(profile.get("id")) != player_id or len(name.split()) < 2 or not verified_plp_url(url, "/zawodnik/"):
        raise ValueError(f"Unknown official opponent scorer ID {player_id}")
    return {"name": name, "profile_url": url}


@lru_cache(maxsize=32)
def event_player_names(source):
    parser = PlayerAnchorParser()
    parser.feed(fetch(source))
    return parser.anchors


def opponent_identity(player_id, source, get_rival):
    try:
        return get_rival(player_id)
    except HTTPError as error:
        if error.code not in {401, 403, 404}:
            raise
        names = {name for identifier, name in event_player_names(source) if identifier == player_id}
        if len(names) != 1:
            raise ValueError(f"Unknown opponent scorer ID {player_id} in {source}") from error
        return {"name": names.pop(), "profile_url": source}


def verified_protocol(match: dict, event: dict, profiles: dict, get_rival=rival_profile) -> dict:
    match_id = str(match["id"])
    event_id = str(match["event_id"])
    teams = [str(team) for team in event.get("teams") or []]
    source = str(event.get("link") or "")

    if (
        str(event.get("id")) != event_id
        or len(teams) != 2
        or BOSCH_ID not in teams
        or not plp_url(source)
        or source.rstrip("/") != str(match.get("event_link") or "").rstrip("/")
        or str(event.get("date") or "")[:10] != match["date"]
    ):
        raise ValueError(f"Source event mismatch for {match_id}")

    other_id = next(team for team in teams if team != BOSCH_ID)
    official_results = event.get("results") or {}
    official_team = (official_results.get(BOSCH_ID) or {}).get("goals")
    official_conceded = (official_results.get(other_id) or {}).get("goals")

    if (
        str(official_team) != str(match["gf"])
        or str(official_conceded) != str(match["ga"])
    ):
        raise ValueError(f"Official score does not match saved result: {match_id}")

    performance = event.get("performance") or {}
    bosch_players = performance.get(BOSCH_ID) or {}
    opposing_players = performance.get(other_id) or {}

    if not isinstance(bosch_players, dict) or not isinstance(opposing_players, dict):
        raise ValueError("Cannot identify official team performance tables")

    goals = 0
    scorers = []
    own_goals = 0
    own_goals_conceded = 0
    own_scorers = []

    for player_id, entry in bosch_players.items():
        if not str(player_id).isdigit() or str(player_id) == "0" or not isinstance(entry, dict):
            continue

        amount, minutes = parse_goals(entry.get("goals"))
        conceded, own_minutes = parse_goals(entry.get("samobje"))
        own_goals_conceded += conceded
        if conceded:
            profile = profiles.get(str(player_id)) or {}
            name = str(profile.get("resolved_name") or "")
            if len(name.split()) < 2:
                raise ValueError(f"Unknown official own-goal scorer ID {player_id}")
            if len(own_minutes) != conceded:
                raise ValueError(f"Missing official own-goal minutes for {player_id}")
            own_scorers.append({
                "player_id": str(player_id), "name": name,
                "goals": conceded, "minutes": own_minutes, "source_url": source,
            })
        if amount == 0:
            continue

        profile = profiles.get(str(player_id)) or {}
        name = str(profile.get("resolved_name") or "")
        if len(name.split()) < 2:
            raise ValueError(f"Unknown official goal scorer ID {player_id}")
        if len(minutes) != amount:
            raise ValueError(f"Missing official scoring minutes for {player_id}")

        scorers.append({
            "name": name,
            "player_id": str(player_id),
            "goals": amount,
            "own_goals": 0,
            "goal_minutes": minutes,
            "profile_url": profile.get("profile_url") or source,
        })
        goals += amount

    rival_goals, rival_own = [], []
    for player_id, entry in opposing_players.items():
        if not str(player_id).isdigit() or str(player_id) == "0" or not isinstance(entry, dict):
            continue
        own_amount, own_minutes = parse_goals(entry.get("samobje"))
        own_goals += own_amount
        if tracked_fixture(match):
            goals_scored, minutes = parse_goals(entry.get("goals"))
            for count, times, group in ((goals_scored, minutes, rival_goals), (own_amount, own_minutes, rival_own)):
                if not count:
                    continue
                unknown = group is rival_goals and count == 1 and not times and match["ga"] == 1
                if count != len(times) and not unknown:
                    raise ValueError(f"Missing official opponent goal minutes for {player_id}")
                group.append({**opponent_identity(str(player_id), source, get_rival),
                              **({"minute_uncertain": True} if unknown else {}), "player_id": str(player_id), "minutes": times})
    if tracked_fixture(match) and sum(len(r["minutes"]) or int(r.get("minute_uncertain", False)) for r in rival_goals) + own_goals_conceded != int(match["ga"]):
        raise ValueError("Opponent scorers do not reconcile with the official result")

    if own_goals_conceded:
        opponent_goals = sum(
            parse_goals(entry.get("goals"))[0]
            for player_id, entry in opposing_players.items()
            if str(player_id).isdigit() and str(player_id) != "0" and isinstance(entry, dict)
        )
        if opponent_goals + own_goals_conceded != int(match["ga"]):
            raise ValueError("Conceded goals do not reconcile with individual own-goal evidence")

    if goals + own_goals != int(match["gf"]):
        raise ValueError(
            f"Goal source does not reconcile: {goals} player + "
            f"{own_goals} opponent own != {match['gf']} official"
        )

    return {
        "id": match_id,
        "sid": str(match["sid"]),
        "date": match["date"],
        "opponent": match["opponent"],
        "event_url": source,
        "score": f"{match['gf']}:{match['ga']}",
        "official_team_goals": int(match["gf"]),
        "page_status": "ok",
        "protocol_player_goals": goals,
        "protocol_on_field_goals": goals,
        "opponent_own_goals": own_goals,
        "bosch_own_goals": own_goals_conceded,
        "bosch_own_goal_scorers": own_scorers,
        "unreadable_goal_markers": 0,
        "unreadable_goal_marker_players": [],
        "scorers": scorers,
        **({"opponent_scorers": rival_goals, "opponent_own_goal_scorers": rival_own} if tracked_fixture(match) else {}),
        "administrative_goals": 0,
        "audit_origin": "plp_event_api_verified",
    }


def extend(
    archive: dict,
    fixtures: list[dict],
    profiles: dict,
    fetch=get_event,
) -> tuple[dict, dict]:
    retained = list(archive.get("matches") or [])
    indexed = {str(row["id"]) for row in retained}

    if len(indexed) != len(retained) or len(retained) < 113:
        raise ValueError("Existing 113-match historical audit is incomplete")

    by_id = {str(r["id"]): r for r in retained}
    added = []
    pending = []

    for match in sorted(fixtures, key=lambda item: (item["date"], str(item["id"]))):
        match_id = str(match["id"])
        previous = by_id.get(match_id)
        if previous is not None and (not tracked_fixture(match) or previous.get("administrative_goals")
                                     or ("opponent_scorers" in previous and
                                         (not previous.get("opponent_own_goals") or "opponent_own_goal_scorers" in previous))):
            continue

        if not str(match.get("event_id") or "").isdigit() or not plp_url(
            str(match.get("event_link") or "")
        ):
            pending.append({
                "id": match_id,
                "date": match.get("date"),
                "reason": "Missing official numeric event ID or source URL",
                "source_url": match.get("event_link") or "",
            })
            continue

        try:
            item = verified_protocol(match, fetch(str(match["event_id"])), profiles)
            if previous is None:
                retained.append(item)
                by_id[match_id] = item
                added.append(match_id)
            else:
                # Supply only missing details in an older verified protocol.
                if any(previous.get(k) != item[k] for k in ("score", "event_url", "opponent_own_goals", "bosch_own_goals")):
                    raise ValueError("New opponent details conflict with the saved protocol")
                merged = dict(previous)
                for field in ("opponent_scorers", "opponent_own_goal_scorers", "bosch_own_goal_scorers"):
                    merged.setdefault(field, item[field])
                retained[retained.index(previous)] = merged
                by_id[match_id] = merged
        except Exception as error:
            pending.append({
                "id": match_id,
                "date": match.get("date"),
                "reason": f"{type(error).__name__}: {error}",
                "source_url": match["event_link"],
            })

    return {**archive, "matches": retained}, {
        "newly_verified_match_ids": added,
        "pending": pending,
    }


def save_json(path: Path, payload: dict) -> None:
    content = json.dumps(payload, indent=2, ensure_ascii=False) + "\n"
    if not path.exists() or path.read_text(encoding="utf-8") != content:
        path.write_text(content, encoding="utf-8")


def extend_own_goal_evidence(previous: dict, protocols: dict) -> dict:
    """Publish verified new attributions through the existing own-goal archive."""
    events = list(previous.get("events") or [])
    indexed = {(str(row["match_id"]), str(row["player_id"])): row for row in events}
    for match in protocols.get("matches") or []:
        for scorer in match.get("bosch_own_goal_scorers") or []:
            row = {"match_id": str(match["id"]), **scorer}
            key = (row["match_id"], row["player_id"])
            if key in indexed:
                saved = indexed[key]
                if (saved["goals"] != row["goals"] or
                        ("minutes" in saved and saved["minutes"] != row["minutes"])):
                    raise ValueError(f"Own-goal evidence conflicts with archive: {key}")
                if "minutes" not in saved:
                    updated = {**saved, "minutes": row["minutes"], "source_url": row["source_url"]}
                    events[events.index(saved)] = updated
                    indexed[key] = updated
                continue
            indexed[key] = row
            events.append(row)
    return {**previous, "events": events}


def main() -> None:
    league = json.loads((DATA / "league_updates.json").read_text(encoding="utf-8"))
    profiles = json.loads((DATA / "player_profile_map.json").read_text(encoding="utf-8"))
    archive = json.loads(INDEX.read_text(encoding="utf-8"))
    site = json.loads((ROOT / "docs/assets/data.json").read_text(encoding="utf-8"))
    recorded_ids = {str(row["id"]) for row in site["matches"] if row.get("videos")}
    uploads = json.loads((DATA / "video_updates.json").read_text(encoding="utf-8"))
    for video in uploads["videos"]:
        binding = uploads.get("manual_bindings", {}).get(video["id"], video)
        if binding.get("match_id"):
            recorded_ids.add(str(binding["match_id"]))
    fixtures = [{**row, "videos": str(row["id"]) in recorded_ids} for row in league.get("matches") or []]
    merged, audit = extend(archive, fixtures, profiles)
    own_path = DATA / "bosch_own_goal_evidence.json"
    own_evidence = json.loads(own_path.read_text(encoding="utf-8"))
    updated_own_evidence = extend_own_goal_evidence(own_evidence, merged)
    save_json(own_path, updated_own_evidence)
    save_json(INDEX, merged)
    save_json(PENDING, audit)
    print(
        f"Goal protocols: {len(merged['matches'])} verified, "
        f"new={len(audit['newly_verified_match_ids'])}, "
        f"pending={len(audit['pending'])}",
        flush=True,
    )
    for item in audit["pending"][:12]:
        print(f"GOAL PENDING {item['id']}: {item['reason']}", flush=True)


if __name__ == "__main__":
    main()
