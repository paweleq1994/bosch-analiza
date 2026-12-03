"""Require evidence before creating minute-perfect YouTube links for PLP goals."""
from __future__ import annotations

from pathlib import Path
from collections import defaultdict
import json
import math
import re
from statistics import median

from sync_videos import video_source_priority

ROOT = Path(__file__).resolve().parents[1]
FILE = ROOT / "data/video_goal_evidence.json"
REPORT = ROOT / "reports/video-goal-review-queue.md"
VID = re.compile(r"^[A-Za-z0-9_-]{11}$")
AUDIO_METHOD = "matched_recording_audio"
AUDIO_OFFSETS = (-40, -10, 20)
AUDIO_WINDOW_SECONDS = 30


def chapter_time(line: str, scorer: str, minute: str) -> int | None:
    """Accept an uploader timecode explicitly identifying the scorer, goal and match minute."""
    clock = re.match(r"^\s*(?:(\d{1,2}):)?(\d{1,2}):([0-5]\d)\s+(.+)$", line)
    if not clock or not scorer.strip() or (clock[1] and int(clock[2]) >= 60):
        return None
    label = clock[4].casefold()
    names = (scorer.casefold(), scorer.split()[-1].casefold())
    fields = [r"\b(?:gol|bramka|goal)\b",
              r"(?<!\w)(?:" + "|".join(map(re.escape, names)) + r")(?!\w)",
              r"(?<![\d:])" + re.escape(minute) + r"\s*(?:['′’]|\.\s*min\b|\s*min\b)"]
    for field in fields:
        label, count = re.subn(field, "", label, count=1)
        if count != 1:
            return None
    if not re.fullmatch(r"[\s.,()\[\]:–—-]*", label):
        return None
    return int(clock[1] or 0) * 3600 + int(clock[2]) * 60 + int(clock[3])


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
        (r["match_id"], r.get("side", "bosch"), r["player_id"], r["minute"], r["video_id"]): r
        for r in source_entries if r.get("preferred_segment") and r.get("verification_source") == "observed_video_frame"
    }
    verified = []
    keys = set()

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
        if review_method == AUDIO_METHOD:
            proof = row.get("audio_alignment") or {}
            anchor_id = proof.get("reference_video_id")
            anchor = anchors.get((match_id, side, player_id, minute, anchor_id))
            if (not anchor or anchor_id == video_id or video_source_priority(video.get("channel")) != 0
                    or video.get("segment") != anchor["preferred_segment"]
                    or proof.get("reference_seconds") != anchor["timestamp_seconds"]
                    or aligned_goal_time(proof.get("windows") or []) != timestamp):
                raise ValueError("Goal audio does not align with the reviewed source")
        scorer_key = "opponent_scorers" if side == "opponent" else "scorers"
        scorer = next((
            entry for entry in protocol.get(scorer_key) or []
            if str(entry["player_id"]) == player_id
            and minute in [str(value) for value in entry.get("minutes") or []]
        ), None)
        if scorer is None:
            raise ValueError("Goal timestamp does not match proven PLP scorer and minute")

        if review_method == "official_youtube_chapter" and "author_timecode" in row:
            proof = row["author_timecode"]
            requested = any(r.get("preferred_segment") == video.get("segment") and r["match_id"] == match_id
                            and r["player_id"] == player_id and r["minute"] == minute
                            and r.get("side", "bosch") == side for r in anchors.values())
            if (not requested or video_source_priority(video.get("channel")) != 0
                    or proof.get("video_id") != video_id
                    or chapter_time(proof.get("line", ""), scorer["name"], minute) != timestamp):
                raise ValueError("Invalid uploader goal timecode")

        duration = next((
            item["length_seconds"]
            for item in match.get("videos") or []
            if str(item.get("video_id")) == video_id
            and type(item.get("length_seconds")) is int
        ), None)
        if duration is not None and timestamp >= duration:
            raise ValueError("Playback timestamp exceeds video duration")

        key = (match_id, side, player_id, minute, video_id)
        if key in keys:
            raise ValueError("Duplicate goal timestamp")
        keys.add(key)
        verified.append({
            "match_id": match_id, "player_id": player_id,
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
        key = (cue["match_id"], cue["side"], cue["player_id"], cue["minute"])
        by_goal[key].append(cue)
    primary = []
    for recordings in by_goal.values():
        best, *others = sorted(recordings, key=lambda cue: video_source_priority(cue["channel"]))
        if others:
            best = {**best, "fallbacks": [{"channel": cue["channel"], "url": cue["url"]} for cue in others]}
        primary.append(best)
    return primary

def report(database: dict, verified: list[dict]) -> str:
    proven = {(r["match_id"], r["side"], r["player_id"], r["minute"]) for r in verified}
    pending = []
    for match in database["matches"]:
        if not (match.get("goal_protocol") or {}).get("verified") or not match.get("videos"):
            continue
        clips = [
            video for video in match["videos"]
            if VID.fullmatch(str(video.get("video_id") or ""))
        ]
        protocol = match["goal_protocol"]
        players = [("bosch", s) for s in protocol.get("scorers") or []]
        players.extend(("opponent", s) for s in protocol.get("opponent_scorers") or [])
        for side, scorer in players:
            for minute in scorer.get("minutes") or []:
                if (str(match["id"]), side, str(scorer["player_id"]), str(minute)) in proven:
                    continue
                links = " · ".join(
                    f"[{v.get('segment') or 'Nagranie'}](https://www.youtube.com/watch?v={v['video_id']})"
                    for v in clips
                )
                pending.append(
                    f"| [PLP {match['id']}]({match['goal_protocol']['source_url']}) | "
                    f"{scorer['name']} | {minute}′ | {links} |"
                )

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
        "## Gole oczekujące na weryfikację",
        "",
        "| Mecz | Strzelec | Minuta PLP | Nagrania do weryfikacji |",
        "|---|---|---|---|",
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
    text = report(database, verified)
    REPORT.parent.mkdir(parents=True, exist_ok=True)
    if not REPORT.exists() or REPORT.read_text(encoding="utf-8") != text:
        REPORT.write_text(text, encoding="utf-8")
    print(f"Verified goal timestamps: {len(verified)}")


if __name__ == "__main__":
    main()
