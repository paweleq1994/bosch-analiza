"""Open one GitHub review when a requested camera is available without a verified goal cue."""
import json
import re
import subprocess

from indoor_goals import covers, events, goal_key, scheduled_fixture, tracked_fixture
from sync_videos import PLP, norm, video_source_priority
from video_goal_evidence import FILE, ROOT, VID, validate


def half_title(title):
    return re.split(r"\b(?:(?:ii|i|1|2) po(?:lowa)?|(?:second|first|2nd|1st) half)\b", norm(title), maxsplit=1)[0].strip()


def requested_halves(ref, preferred):
    segment = ref["preferred_segment"]
    # A delayed upload can still need review after the automatic fixture date window.
    other_half = {half_title(v["title"]) for v in preferred if v.get("match_id") == ref["match_id"]
                  and v.get("segment") in {"I połowa", "II połowa"} - {segment}}
    return [v for v in preferred if VID.fullmatch(v["id"]) and v.get("segment") == segment
                  and (v.get("match_id") == ref["match_id"] or
                       (not v.get("match_id") and v.get("status") == "needs_review"
                        and half_title(v["title"]) in other_half))]


def delayed_fixture(video, database):
    """Offer an unassigned second camera half for human confirmation only."""
    segment = video.get("segment")
    if (video.get("match_id") or video.get("status") != "needs_review"
            or video_source_priority(video.get("channel")) != 0 or segment not in {"I połowa", "II połowa"}):
        return None
    sibling = "I połowa" if segment == "II połowa" else "II połowa"
    title = half_title(video["title"])
    ids = {v["match_id"] for v in database["videos"] if v.get("match_id") and v.get("segment") == sibling
           and video_source_priority(v.get("channel")) == 0 and half_title(v["title"]) == title}
    if len(ids) == 1:
        return next((m for m in database["matches"] if str(m["id"]) in ids and tracked_fixture(m)
                     and m["date"] <= video.get("date", "")), None)
    return None


def gh(*arguments):
    return subprocess.run(["gh", "issue", *arguments], capture_output=True, text=True,
                          encoding="utf-8", check=True, timeout=30).stdout


def update_reviews(database, source, issue=gh):
    cues = validate(database, source)
    preferred = [v for v in database["videos"] if video_source_priority(v.get("channel")) == 0]
    for ref in source["entries"]:
        segment = ref.get("preferred_segment")
        if not segment:
            continue
        key = (ref["match_id"], ref["player_id"], ref.get("side", "bosch"), ref["minute"])
        same_goal = [c for c in cues if (c["match_id"], c["player_id"], c["side"], c["minute"]) == key]
        anchor = next(c for c in same_goal if c["video_id"] == ref["video_id"])
        confirmed = next((c for c in same_goal if video_source_priority(c["channel"]) == 0), None)
        candidates = requested_halves(ref, preferred)
        if not candidates and not confirmed:
            continue
        marker = "<!-- bosch-goal-review:" + ":".join(key) + " -->"
        title = f"Nagranie Marty do sprawdzenia · {anchor['scorer_name']} {key[3]}′ · PLP {key[0]}"
        items = json.loads(issue("list", "--state", "all", "--search", f'"{title}" in:title',
                                 "--json", "number,title,body,state,author", "--limit", "100"))
        item = next((i for i in items if i["title"] == title and marker in i["body"]
                     and i["author"]["login"] in {"github-actions[bot]", "app/github-actions"}), None)
        if confirmed:
            if item and item["state"] == "OPEN":
                issue("close", str(item["number"]), "--comment", "Opublikowano nagranie Marty. " + confirmed["url"])
        elif not item:
            links = "\n".join(f"- [Nagranie Marty](https://www.youtube.com/watch?v={v['id']})" for v in candidates)
            body = (f"{marker}\n\nPojawiła się {segment} spotkania. Do potwierdzenia pozostaje czas akcji "
                    f"przy golu {anchor['scorer_name']} z {key[3]}. minuty.\n\n{links}\n"
                    f"- [Ta sama akcja w PLP]({anchor['url']})\n- [Oficjalny protokół]({anchor['source_url']})\n\n"
                    "Synchronizacja ponawia próbę co godzinę. Możesz też obejrzeć akcję i w zakładce "
                    "**Actions → Bosch data sync → Run workflow** wpisać identyfikator filmu Marty i czas "
                    "odtwarzacza w formacie MM:SS. Po potwierdzeniu czasu PLP pozostanie jako zapas.")
            issue("create", "--title", title, "--body", body)


    update_fixture_reviews(database, cues, issue)


def update_fixture_reviews(database, cues, issue):
    watched = [m for m in database["matches"] if scheduled_fixture(m)]
    if not watched:
        return
    by_id = {v["id"]: v for v in database["videos"] if video_source_priority(v.get("channel")) <= PLP}
    recordings = {}
    for video in by_id.values():
        if not video.get("match_id"):
            possible = delayed_fixture(video, database)
            if not possible:
                continue
            video = {**video, "match_id": str(possible["id"])}
        recordings.setdefault(video["match_id"], []).append(video)
    watched = [m for m in watched if recordings.get(str(m["id"]))]
    if not watched:
        return
    issues = json.loads(issue("list", "--state", "all", "--search", '"Bramki" in:title',
                              "--json", "number,title,body,state,author", "--limit", "1000"))
    for m in watched:
        mid = str(m["id"])
        orlik = m.get("season", "").replace("Orlik ", "Orlika ", 1) if m.get("season", "").startswith("Orlik ") else None
        marker = f"<!-- bosch-{'orlik' if orlik else 'indoor'}-goals:{mid} -->"
        item = next((i for i in issues if marker in i["body"]
                     and i["author"]["login"] in {"github-actions[bot]", "app/github-actions"}), None)
        goals = events(m)
        todo = []
        for g in goals:
            side = "bosch" if g["side"] == "bosch" else "rywal"
            for rank in range(PLP + 1):
                clips = [v for v in recordings[mid] if video_source_priority(v["channel"]) == rank and covers(g, v)]
                if not clips or any(goal_key(c) == goal_key(g) and c["video_id"] in {v["id"] for v in clips} for c in cues):
                    continue
                suffix = f" {g['occurrence']}" if g["occurrence"] > 1 else ""
                options = " · ".join(f"[{v['channel']} {v.get('segment') or ''}](https://www.youtube.com/watch?v={v['id']}) "
                                     f"`{v['id']} MM:SS {side} {g['player_id']} {g['minute']}{suffix}`" for v in clips)
                todo.append(f"- {side.capitalize()}, {g['name']}, {g['minute']}′ — {options}")
        protocol = m.get("goal_protocol") or {}
        on_field = m["gf"] + m["ga"] - protocol.get("administrative_goals", 0)
        if on_field and (not protocol.get("verified") or len(goals) < on_field):
            todo.append("- Oczekuje na pełny protokół PLP ze strzelcami i minutami goli.")
        if not todo:
            if item and item["state"] == "OPEN":
                issue("close", str(item["number"]), "--comment", "Wszystkie gole z dostępnych nagrań mają potwierdzony czas.")
            continue
        title = f"Bramki {orlik or 'hali'} · Bosch – {m['opponent']} · {m['date']}"
        body = (f"{marker}\n\n[Protokół PLP]({m['event_link']})\n\n"
                "Po obejrzeniu akcji wpisz czas odtwarzacza w miejsce MM:SS. Skopiuj wpis do "
                "**Actions → Bosch data sync → Run workflow**. Kilka wpisów można oddzielić średnikiem.\n\n"
                + "\n".join(todo))
        if not item:
            issue("create", "--title", title, "--body", body)
        else:
            if item["state"] == "CLOSED":
                issue("reopen", str(item["number"]))
            if body != item["body"]:
                issue("edit", str(item["number"]), "--body", body)


if __name__ == "__main__":
    update_reviews(json.loads((ROOT / "docs/assets/data.json").read_text(encoding="utf-8")),
                   json.loads(FILE.read_text(encoding="utf-8")))
