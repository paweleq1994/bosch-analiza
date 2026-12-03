"""Open one GitHub review when a requested camera is available without a verified goal cue."""
import json
import re
import subprocess

from sync_videos import norm, video_source_priority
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


if __name__ == "__main__":
    update_reviews(json.loads((ROOT / "docs/assets/data.json").read_text(encoding="utf-8")),
                   json.loads(FILE.read_text(encoding="utf-8")))
