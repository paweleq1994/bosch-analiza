"""Require evidence before creating minute-perfect YouTube links for PLP goals."""
from __future__ import annotations

from pathlib import Path
from collections import defaultdict
import json
import math
import re
from statistics import median

from indoor_goals import covers, events, goal_key, tracked_fixture
from sync_videos import PLP, video_source_priority

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "data/video_goal_evidence.json"
REPORT = ROOT / "reports/video-goal-review-queue.md"
VID = re.compile(r"^[A-Za-z0-9_-]{11}$")
AUDIO_METHOD = "matched_recording_audio"
AUDIO_OFFSETS = (-40, -10, 20)
AUDIO_WINDOW_SECONDS = 30


def chapter_time(line: str, scorer: str, minute: str, *, own=False) -> int | None:
    """Accept an uploader timecode explicitly identifying the scorer, goal and match minute."""
    clock = re.match(r"^\s*(?:(\d{1,2}):)?(\d{1,2}):([0-5]\d)\s+(.+)$", line)
    if not clock or not scorer.strip() or (clock[1] and int(clock[2]) >= 60):
        return None
    label = clock[4].casefold()
    words = scorer.casefold().split()
    names = (scorer.casefold(), " ".join(reversed(words)), words[-1], words[0])
    goal_label = r"\b(?:gol samobójczy|bramka samobójcza|samobój|own goal)\b" if own else r"\b(?:gol|bramka|goal)\b"
    fields = [goal_label,
              r"(?<!\w)(?:" + "|".join(map(re.escape, names)) + r")(?!\w)",
              r"(?<![\d:])" + re.escape(minute) + r"\s*(?:['′’]|\.\s*min\b|\s*min\b)"]
    for field in fields:
        label, count = re.subn(field, "", label, count=1)
        if count != 1:
            return None
    if not re.fullmatch(r"[\s.,()\[\]:–—-]*", label):
        return None
    return int(clock[1] or 0) * 3600 + int(clock[2]) * 60 + int(clock[3])


def identify_chapter(line, goals):
    matches = [(goal_key(g), stamp) for g in goals
               if (stamp := chapter_time(line, g["name"], g["minute"], own=g["own_goal"])) is not None]
    return matches[0] if len(matches) == 1 else None


def aligned_goal_time(windows: list[dict]) -> int | None:
    """Require a unique match through the action and an independent stretch of play."""
    if not isinstance(windows, list) or not all(isinstance(w, dict) for w in windows):
        return None
    if [window.get("reference_offset") for window in windows] != list(AUDIO_OFFSETS):
        return None
    estimates = []
    for window in windows:
        start, peak, runner_up = (window.get(k) for k in ("target_start", "peak", "runner_up"))
        if not all(type(v) in (float, int) and math.isfinite(v) for v in (start, peak, runner_up)):
            return None
        if start < 0 or not -1 <= runner_up <= peak <= 1:
            return None
        if peak >= 0.075 and peak - runner_up >= 0.023:
            estimates.append(start - window["reference_offset"])
        elif window["reference_offset"] == -10:
            return None
    if len(estimates) < 2 or min(estimates) < 0 or max(estimates) - min(estimates) > 0.35:
        return None
    return math.floor(median(estimates))


def validate(database: dict, source: dict) -> list[dict]:
    matches = {str(item["id"]): item for item in database["matches"]}
    videos = {str(item["id"]): item for item in database["videos"]}
    source_entries = source.get("entries") or []
    anchors = {
        (goal_key(r), r["video_id"]): r
        for r in source_entries if r.get("verification_source") in {"observed_video_frame", "official_youtube_chapter"}
    }
    protocol_events = {mid: events(m) for mid,m in matches.items() if tracked_fixture(m)}
    verified = []
    keys = set()
    playback_times = set()

    for row in source_entries:
        match_id = str(row.get("match_id") or "")
        player_id = str(row.get("player_id") or "")
        minute = str(row.get("minute") or "")
        video_id = str(row.get("video_id") or "")
        timestamp = row.get("timestamp_seconds")
        review_method = row.get("verification_source")
        verified_by = str(row.get("verified_by") or "").strip()
        reviewed_at = str(row.get("verified_at") or "")

        if not VID.fullmatch(video_id) or type(timestamp) is not int or timestamp < 0:
            raise ValueError("Invalid video ID or playback timestamp")
        if review_method not in {"observed_video_frame", "official_youtube_chapter", "broadcast_commentary_captions", AUDIO_METHOD}:
            raise ValueError("Goal timestamp has no verifiable review method")
        if len(verified_by) < 2 or not re.fullmatch(r"20\d{2}-\d{2}-\d{2}", reviewed_at):
            raise ValueError("Goal timestamp requires an identified reviewer and date")

        match = matches.get(match_id)
        video = videos.get(video_id)
        if not match or not video or str(video.get("match_id")) != match_id:
            raise ValueError("Unlinked goal video and official fixture")
        if review_method == "broadcast_commentary_captions":
            caption = row.get("subtitle_evidence") or {}
            if (video.get("review_category") != "official_match_broadcast"
                    or caption.get("video_url") != f"https://www.youtube.com/watch?v={video_id}"
                    or caption.get("at_seconds") != timestamp
                    or len(str(caption.get("text") or "").strip()) < 5
                    or caption.get("captions") != "auto-generated"):
                raise ValueError("Commentary cue requires dated official broadcast caption evidence")
        protocol = match.get("goal_protocol") or {}
        if not protocol.get("verified"):
            raise ValueError("Cannot timestamp an unverified goal protocol")

        side = row.get("side", "bosch")
        if side not in {"bosch", "opponent"}:
            raise ValueError("Invalid scoring side")
        key = goal_key(row)
        occurrence = key[-1]
        if type(occurrence) is not int or occurrence < 1:
            raise ValueError("Invalid goal occurrence")
        season_goals = protocol_events.get(match_id)
        if season_goals is not None:
            scorer = next((g for g in season_goals if goal_key(g) == key), None)
            if scorer and not covers(scorer, video):
                raise ValueError("Goal is outside the recorded half")
        else:
            group = "opponent_scorers" if side == "opponent" else "scorers"
            scorer = next((s for s in protocol.get(group, []) if str(s["player_id"]) == player_id
                           and list(map(str, s.get("minutes", []))).count(minute) >= occurrence), None)
        if scorer is None:
            raise ValueError("Goal timestamp does not match proven PLP scorer and minute")

        if review_method == AUDIO_METHOD:
            proof = row.get("audio_alignment") or {}
            anchor_id = proof.get("reference_video_id")
            anchor = anchors.get((key, anchor_id))
            if season_goals is None:
                cameras_allowed = (anchor and anchor.get("preferred_segment") == video.get("segment")
                                   and video_source_priority(video.get("channel")) == 0)
            else:
                cameras = {video_source_priority(videos[v].get("channel"))
                                   for v in (anchor_id, video_id) if v in videos}
                cameras_allowed = len(cameras) == 2 and max(cameras) <= PLP
            if (not anchor or not cameras_allowed or anchor_id == video_id
                    or proof.get("reference_seconds") != anchor["timestamp_seconds"]
                    or aligned_goal_time(proof.get("windows") or []) != timestamp):
                raise ValueError("Goal audio does not align with the reviewed source")

        if review_method == "official_youtube_chapter" and season_goals is not None and not row.get("author_timecode"):
            raise ValueError("Missing uploader goal timecode")
        if review_method == "official_youtube_chapter" and "author_timecode" in row:
            proof = row["author_timecode"]
            line = proof.get("line", "")
            if season_goals is not None:
                valid = (video_source_priority(video.get("channel")) <= PLP
                         and identify_chapter(line, season_goals) == (key, timestamp))
            else:
                valid = (video_source_priority(video.get("channel")) == 0
                         and chapter_time(line, scorer["name"], minute) == timestamp
                         and any(k == key and r.get("preferred_segment") == video.get("segment")
                                 for (k, _), r in anchors.items()))
            if not valid or proof.get("video_id") != video_id:
                raise ValueError("Invalid uploader goal timecode")

        duration = next((
            item["length_seconds"]
            for item in match.get("videos") or []
            if str(item.get("video_id")) == video_id
            and type(item.get("length_seconds")) is int
        ), None)
        if duration is not None and timestamp >= duration:
            raise ValueError("Playback timestamp exceeds video duration")

        key = (*key, video_id)
        if key in keys:
            raise ValueError("Duplicate goal timestamp")
        keys.add(key)
        if season_goals is not None:
            if (video_id, timestamp) in playback_times:
                raise ValueError("Two goals cannot share the same playback timestamp in this recording")
            playback_times.add((video_id, timestamp))
        verified.append({
            "match_id": match_id, "player_id": player_id,
            **({"own_goal": True} if scorer.get("own_goal") else {}),
            **({"occurrence": occurrence} if occurrence != 1 else {}),
            "side": side, "scorer_name": scorer["name"],
            "channel": video.get("channel") or "",
            "minute": minute, "video_id": video_id,
            "timestamp_seconds": timestamp,
            "verification_source": review_method,
            "verified_by": verified_by,
            "verified_at": reviewed_at,
            "source_url": protocol["source_url"],
            "url": f"https://www.youtube.com/watch?v={video_id}&t={timestamp}s",
            "review_notes": str(row.get("review_notes") or ""),
            "review_frame": str(row.get("review_frame") or ""),
            **({"author_timecode": row["author_timecode"]} if "author_timecode" in row else {}),
            **({"audio_alignment": row["audio_alignment"]} if review_method == AUDIO_METHOD else {}),
            **({"subtitle_evidence": row["subtitle_evidence"]} if review_method == "broadcast_commentary_captions" else {}),
        })

    return verified


def preferred_goal_recordings(verified: list[dict]) -> list[dict]:
    """Choose one verified time per goal and keep the other angles as backups."""
    by_goal = defaultdict(list)
    for cue in verified:
        key = goal_key(cue)
        by_goal[key].append(cue)
    primary = []
    for recordings in by_goal.values():
        best, *others = sorted(recordings, key=lambda cue: video_source_priority(cue["channel"]))
        if others:
            best = {**best, "fallbacks": [{"channel": cue["channel"], "url": cue["url"]} for cue in others]}
        primary.append(best)
    return primary

def report(database: dict, verified: list[dict], pending_reviews=()) -> str:
    proven = {goal_key(r) for r in verified}
    pending = []
    notes = {goal_key(row): row["note"] for row in pending_reviews}
    for match in database["matches"]:
        if not (match.get("goal_protocol") or {}).get("verified") or not match.get("videos"):
            continue
        clips = [
            video for video in match["videos"]
            if VID.fullmatch(str(video.get("video_id") or ""))
        ]
        protocol = match["goal_protocol"]
        for goal in events(match):
            if goal_key(goal) in proven:
                continue
            eligible = [v for v in clips if covers(goal, {**v, "match_id": str(match["id"])})]
            links = " · ".join(f"[{v.get('segment') or 'Nagranie'}](https://www.youtube.com/watch?v={v['video_id']})"
                               for v in eligible)
            detail = notes.get(goal_key(goal), "")
            minute = "brak w PLP" if goal["minute"] == "?" else goal["minute"] + "′"
            pending.append(f"| [PLP {match['id']}]({protocol['source_url']}) | "
                           f"{goal['name']} | {minute} | {links or 'Brak nagrania tej połowy'} | {detail} |")

    cup_goals = []
    for video in database.get("videos", []):
        for goal in video.get("cup_goals", []):
            stamp = goal["timestamp_seconds"]
            url = f"https://www.youtube.com/watch?v={video['id']}&t={stamp}s"
            cup_goals.append(f"| [{video['title']}]({video['verification_source']}) | {goal['score']} | "
                             f"{goal['scorer']} · {goal['minute']}′ | [YouTube {stamp} s]({url}) |")

    lines = [
        "# Bosch — kolejka potwierdzania momentów bramek w filmach YouTube",
        "",
        "Minuta meczu i czas nagrania nie są równoważne. Montaż, opóźniony",
        "start nagrania, dogrywka i różne połowy wymagają obejrzenia materiału.",
        f"Potwierdzone linki: **{len(proven)}**.",
        f"Niepotwierdzone gole w meczach z filmem: **{len(pending)}**.",
        "",
        "## Zweryfikowane odnośniki do akcji lub komentarza gola",
        "",
        "Znacznik wskazuje obejrzaną fazę akcji albo jawnie oznaczony komentarz gola w oficjalnej transmisji. To czas odtwarzacza lub napisu, nie przeliczenie minuty meczu.",
        "",
        "| Mecz / zawodnik / minuta PLP | Sekunda filmu | Dowód przeglądu |",
        "|---|---:|---|",
        *[
            f"| [PLP {r['match_id']}]({r['source_url']}) / {r['scorer_name']} "
            f"({'rywal' if r['side'] == 'opponent' else 'Bosch'}) / {r['minute']}′ | "
            f"[YouTube {r['timestamp_seconds']} s]({r['url']}) | "
            f"{r.get('review_notes', '').replace('|', '¦')} |"
            for r in verified
        ],
        "",
        *(["## Bramki Superpucharu", "", "| Mecz | Wynik po golu | Strzelec | Nagranie |",
           "|---|---|---|---|", *cup_goals, ""] if cup_goals else []),
        "## Gole oczekujące na weryfikację",
        "",
        "| Mecz | Strzelec | Minuta PLP | Nagrania do weryfikacji | Ustalenie z przeglądu |",
        "|---|---|---|---|---|",
        *pending,
        "",
        "Aby dodać bezpośredni link, zapisz w pliku data/video_goal_evidence.json",
        "identyfikatory meczu, zawodnika, filmu, minutę PLP, prawdziwy czas wideo",
        "w sekundach, metodę weryfikacji, osobę sprawdzającą i datę.",
        "Czas obejrzanej akcji można przenieść między kamerami po zgodnym dopasowaniu dźwięku.",
        "Pozostałe dowody obejmują obejrzaną akcję, jednoznaczny oficjalny rozdział lub",
        "jawnie oznaczony komentarz gola w napisach oficjalnej transmisji. Komentarz",
        "nie oznacza, że piłka lub strzał są czytelne w kadrze. Samodzielne przeliczenie minut jest zabronione.",
        "",
    ]
    return "\n".join(lines)


def main() -> None:
    database = json.loads((ROOT / "docs/assets/data.json").read_text(encoding="utf-8"))
    payload = json.loads(FILE.read_text(encoding="utf-8"))
    verified = validate(database, payload)
    text = report(database, verified, payload.get("pending_reviews", []))
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    if not REPORT.exists() or REPORT.read_text(encoding="utf-8") != text:
        REPORT.write_text(text, encoding="utf-8")
    print(f"Verified goal timestamps: {len(verified)}")


if __name__ == "__main__":
    main()
