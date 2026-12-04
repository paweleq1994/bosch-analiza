"""Transfer opted-in PLP goal cues to Marta's recording of the same half."""
from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import json
import os
import re
from pathlib import Path
import subprocess
import xml.etree.ElementTree as ET
import sys
from tempfile import TemporaryDirectory
from time import monotonic

import av
import numpy as np

from collections import defaultdict

from indoor_goals import covers, events, goal_identity, goal_key, tracked_fixture
from goal_upload_review import delayed_fixture, requested_halves
from sync_videos import PLP, channel_feed, video_source_priority
from video_goal_evidence import (
    AUDIO_METHOD, AUDIO_OFFSETS, AUDIO_WINDOW_SECONDS, FILE, ROOT, VID, aligned_goal_time, chapter_time, identify_chapter, validate,
)

FRAMES_PER_SECOND = 20
SAMPLE_RATE = 8000
BLOCK = SAMPLE_RATE // FRAMES_PER_SECOND


def audio_features(path: Path) -> np.ndarray:
    """Measure changes in the hall sound across frequency bands every 50 ms."""
    with av.open(str(path)) as container:
        resampler = av.AudioResampler(format="s16", layout="mono", rate=SAMPLE_RATE)
        samples = []
        count = 0
        for frame in container.decode(audio=0):
            for mono in resampler.resample(frame):
                if mono.time is None or abs(mono.time - count / SAMPLE_RATE) > 0.12:
                    raise ValueError("Discontinuous audio clock")
                samples.append(mono.to_ndarray().ravel())
                count += mono.samples
        if count < SAMPLE_RATE * AUDIO_WINDOW_SECONDS:
            raise ValueError("Audio too short for alignment")
    blocks = np.concatenate(samples)[:count // BLOCK * BLOCK].reshape(-1, BLOCK)
    window = np.hanning(BLOCK)
    bands = []
    for i in range(0, len(blocks), 1000):
        spectrum = np.abs(np.fft.rfft(blocks[i:i+1000] * window))
        bands.append(np.log1p(spectrum[:, 10:186].reshape(-1, 22, 8).mean(axis=2)))
    changes = np.diff(np.concatenate(bands), axis=0)
    return np.clip(changes / np.maximum(changes.std(axis=0), 0.01), -4, 4).astype("float32")


def match_windows(reference: np.ndarray, candidate: np.ndarray, seconds: int) -> list[dict]:
    length = AUDIO_WINDOW_SECONDS * FRAMES_PER_SECOND
    if len(candidate) < length + FRAMES_PER_SECOND * 2:
        return []
    energy = np.r_[0, np.cumsum((candidate ** 2).sum(axis=1), dtype="float64")]
    rolling_energy = energy[length:] - energy[:-length]
    matches = []
    for offset in AUDIO_OFFSETS:
        start = (seconds + offset) * FRAMES_PER_SECOND
        if start < 0 or start + length > len(reference):
            return []
        clip = reference[start:start+length]
        correlation = sum(np.correlate(candidate[:, k], clip[:, k], "valid") for k in range(clip.shape[1]))
        scores = correlation / np.sqrt(np.maximum(1, rolling_energy * (clip ** 2).sum()))
        idx = int(scores.argmax())
        peak = float(np.clip(scores[idx], -1, 1))
        # Nearby frames describe the same sound. Compare with the best *other* moment.
        scores[max(0, idx-FRAMES_PER_SECOND):idx+FRAMES_PER_SECOND+1] = -1
        matches.append({"reference_offset": offset, "target_start": idx / FRAMES_PER_SECOND,
                        "peak": round(peak, 5), "runner_up": round(float(scores.max()), 5)})
    return matches


def download_features(folder: Path, video_id: str, channel_id: str, timeout=150) -> np.ndarray:
    if not VID.fullmatch(video_id) or not channel_id:
        raise ValueError("Missing video or channel identity")
    command = [
        sys.executable, "-m", "yt_dlp", "--no-playlist", "--no-warnings", "--quiet",
        "--js-runtimes", "node", "--socket-timeout", "12", "--retries", "1",
        "--fragment-retries", "1", "--max-filesize", "96M",
        "--match-filters", f"channel_id = {channel_id} & duration <= 7200",
        "-f", "ba[language^=pl]/ba[format_note*=original]/ba",
        "-o", str(folder / (video_id + ".%(ext)s")), "--print", "after_move:filepath",
        f"https://www.youtube.com/watch?v={video_id}",
    ]
    result = subprocess.run(command, capture_output=True, text=True, timeout=timeout)
    if result.returncode:
        # Keep signed URLs and other transient request details out of the public job log.
        message = result.stderr.lower()
        reason = next((label for fragment, label in (
            ("not a bot", "YouTube requires sign-in"), ("sign in", "YouTube requires sign-in"),
            ("http error 403", "YouTube returned HTTP 403"), ("http error 429", "YouTube returned HTTP 429"),
            ("requested format", "No compatible public audio format"), ("timed out", "Download timed out"),
            ("video unavailable", "Video unavailable"),
        ) if fragment in message), "Public audio download failed")
        raise ValueError(reason)
    for path in folder.glob(video_id + ".*"):
        if str(path) == result.stdout.strip():
            return audio_features(path)
    raise ValueError("No complete public audio track from the expected channel")


def sync(database: dict, source: dict, channel_ids: dict, features, feed=None) -> list[dict]:
    verified = validate(database, source)
    entries = source["entries"]
    videos = {v["id"]: v for v in database["videos"]}
    preferred = [v for v in videos.values() if video_source_priority(v.get("channel")) == 0]
    added = []
    for ref in entries:
        segment = ref.get("preferred_segment")
        if not segment or ref["verification_source"] != "observed_video_frame":
            continue
        identity = {k: ref[k] for k in ("match_id", "player_id", "minute")}
        identity["side"] = ref.get("side", "bosch")
        existing = {r["video_id"] for r in [*entries, *added]
                    if all(r.get(k, "bosch" if k == "side" else None) == v for k, v in identity.items())}
        candidates = [v for v in preferred if v.get("match_id") == ref["match_id"] and v.get("segment") == segment]
        if any(v["id"] in existing for v in candidates):
            continue
        if not candidates:
            print(f"Waiting for Marta: match {ref['match_id']}, {segment}, goal {ref['minute']}'.")
        for candidate in candidates:
            if feed:
                try:
                    metadata = feed(channel_ids[candidate["channel"]]).get(candidate["id"], {})
                except (OSError, ET.ParseError):
                    metadata = {}
                scorer = next(c["scorer_name"] for c in verified
                              if c["video_id"] == ref["video_id"] and all(c[k] == v for k, v in identity.items()))
                chapters = [(stamp, line) for line in metadata.get("description", "").splitlines()
                            if (stamp := chapter_time(line, scorer, ref["minute"])) is not None]
                if len(chapters) == 1:
                    timestamp, line = chapters[0]
                    if timestamp < (candidate.get("length_seconds") or 7200):
                        added.append({
                            **identity, "video_id": candidate["id"], "timestamp_seconds": timestamp,
                            "verification_source": "official_youtube_chapter",
                            "verified_by": "GitHub Actions — opis autorki nagrania",
                            "verified_at": datetime.now(timezone.utc).date().isoformat(),
                            "review_notes": "Autorka podała czas gola, nazwisko strzelca i minutę meczu w opisie filmu.",
                            "author_timecode": {"video_id": candidate["id"], "line": line.strip()},
                        })
                        break
            cue = audio_cue(ref, videos[ref["video_id"]], candidate, channel_ids, features)
            if cue:
                added.append(cue)
                break
    sync_fixture_goals(database, entries, added, channel_ids, features, feed)
    return added


def audio_cue(ref, reference, target, ids, features):
    try:
        original = features(reference["id"], ids[reference["channel"]])
        recording = features(target["id"], ids[target["channel"]])
        windows = match_windows(original, recording, ref["timestamp_seconds"])
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"Audio unavailable for {target['id']} ({type(error).__name__}). Will retry.")
        return None
    timestamp = aligned_goal_time(windows)
    if timestamp is None or timestamp >= (target.get("length_seconds") or 7200):
        return None
    return {**goal_identity(ref), "video_id": target["id"], "timestamp_seconds": timestamp,
            "verification_source": AUDIO_METHOD, "verified_by": "GitHub Actions — dopasowanie dźwięku",
            "verified_at": datetime.now(timezone.utc).date().isoformat(),
            "review_notes": "Moment akcji dopasowano do dźwięku tej samej bramki w drugim nagraniu.",
            "audio_alignment": {"reference_video_id": reference["id"],
                                "reference_seconds": ref["timestamp_seconds"], "windows": windows}}


def sync_fixture_goals(database, entries, added, ids, features, feed):
    videos = {v["id"]: v for v in database["videos"]}
    by_match = defaultdict(list)
    for video in videos.values():
        if video_source_priority(video.get("channel")) <= PLP:
            by_match[video.get("match_id")].append(video)
    by_goal = defaultdict(list)
    occupied = set()
    for cue in [*entries, *added]:
        by_goal[goal_key(cue)].append(cue)
        occupied.add((cue["video_id"], cue["timestamp_seconds"]))

    watched = [m for m in database["matches"] if tracked_fixture(m)]
    print(f"Goal sync: {len(watched)} fixtures with footage or scheduled goal coverage.")
    # Rotate the first fixture so delayed matches also receive download time.
    start = int(datetime.now(timezone.utc).timestamp() // 3600) % max(1, len(watched))
    for match in watched[start:] + watched[:start]:
        goals = events(match)
        recordings = by_match[str(match["id"])]
        if not goals or not recordings:
            continue
        # Check each recording for the author's own chapter markers first.
        for video in recordings:
            eligible = [g for g in goals if covers(g, video) and
                        not any(c["video_id"] == video["id"] for c in by_goal[goal_key(g)])]
            if not eligible:
                continue
            lines = video.get("goal_timecodes", [])
            if feed:
                try:
                    metadata = feed(ids[video["channel"]]).get(video["id"])
                    if metadata is not None:
                        lines = metadata.get("description", "").splitlines()
                except (OSError, ET.ParseError):
                    pass
            marks = defaultdict(list)
            at_time = defaultdict(set)
            for line in lines:
                identified = identify_chapter(line, goals)
                if identified:
                    key, stamp = identified
                    marks[key].append((stamp, line))
                    at_time[stamp].add(key)
            for g in eligible:
                key = goal_key(g)
                if len(marks[key]) != 1:
                    continue
                stamp, line = marks[key][0]
                if len(at_time[stamp]) != 1 or (video["id"], stamp) in occupied or stamp >= (video.get("length_seconds") or 7200):
                    continue
                cue = {**goal_identity(g), "video_id": video["id"], "timestamp_seconds": stamp,
                       "verification_source": "official_youtube_chapter",
                       "verified_by": "GitHub Actions — znacznik w opisie filmu",
                       "verified_at": datetime.now(timezone.utc).date().isoformat(),
                       "review_notes": "Czas akcji pochodzi z opisu filmu i odpowiada strzelcowi oraz minucie PLP.",
                       "author_timecode": {"video_id": video["id"], "line": line.strip()}}
                occupied.add((video["id"], stamp))
                by_goal[key].append(cue)
                added.append(cue)
        for g in goals:
            cues = by_goal[goal_key(g)]
            present = {video_source_priority(videos[c["video_id"]].get("channel")) for c in cues}
            for target in recordings:
                rank = video_source_priority(target["channel"])
                if rank in present or not covers(g, target):
                    continue
                for ref in list(cues):
                    original = videos[ref["video_id"]]
                    if (ref["verification_source"] not in {"observed_video_frame", "official_youtube_chapter"}
                            or video_source_priority(original["channel"]) == rank
                            or video_source_priority(original["channel"]) > PLP):
                        continue
                    cue = audio_cue(ref, original, target, ids, features)
                    if cue and (target["id"], cue["timestamp_seconds"]) not in occupied:
                        occupied.add((target["id"], cue["timestamp_seconds"]))
                        cues.append(cue)
                        added.append(cue)
                        present.add(rank)
                        break


def reviewed_time(database, source, value, reviewer, bindings=None):
    """Apply a maintainer's explicit playback time from a manual GitHub Actions run."""
    # New fixtures identify a particular goal as a half often contains several.
    fields = value.strip().split()
    if len(fields) in (5, 6):
        video_id, clock, side, player, minute = fields[:5]
        instance = fields[5] if len(fields) == 6 else "1"
        video = next((v for v in database["videos"] if v["id"] == video_id), {})
        match = next((m for m in database["matches"] if str(m["id"]) == video.get("match_id")), {})
        late = delayed_fixture(video, database) if not match else None
        match = match or late or {}
        if not (reviewer and tracked_fixture(match) and video_source_priority(video.get("channel")) <= PLP
                and re.fullmatch(r"\d{1,3}:[0-5]\d", clock) and instance.isdigit()):
            raise ValueError("Invalid reviewed recording or playback time")
        key = (str(match["id"]), {"bosch": "bosch", "rywal": "opponent"}.get(side.lower()),
               player, minute, int(instance))
        goal = next((g for g in events(match) if goal_key(g) == key and covers(g, {**video, "match_id": str(match["id"])})), None)
        minutes, seconds = map(int, clock.split(":"))
        stamp = minutes * 60 + seconds
        if not goal or stamp >= (video.get("length_seconds") or 7200):
            raise ValueError("Goal or timestamp does not belong to this recording")
        if late:
            if bindings is None or video_id in bindings:
                raise ValueError("This upload requires a separate fixture review")
            video["match_id"] = str(match["id"])
            bindings[video_id] = {"match_id": video["match_id"], "segment": video["segment"],
                                  "reviewed_at": datetime.now(timezone.utc).date().isoformat(),
                                  "review_reason": f"{reviewer} potwierdził spotkanie i moment gola."}
        known = next((c for c in source["entries"] if goal_key(c) == key and c["video_id"] == video_id), None)
        if known:
            if known["timestamp_seconds"] != stamp:
                raise ValueError("A different verified timestamp already exists")
            return []
        return [{**goal_identity(goal), "video_id": video_id, "timestamp_seconds": stamp,
                 "verification_source": "observed_video_frame", "verified_by": reviewer + " (GitHub)",
                 "verified_at": datetime.now(timezone.utc).date().isoformat(),
                 "review_notes": "Czas akcji potwierdzony po obejrzeniu nagrania."}]
    parsed = re.fullmatch(r"([A-Za-z0-9_-]{11})\s+(\d{1,3}):([0-5]\d)", value.strip())
    if not parsed or not reviewer:
        raise ValueError("Enter the reviewed YouTube video ID followed by minutes:seconds")
    video_id, minutes, seconds = parsed.groups()
    stamp = int(minutes) * 60 + int(seconds)
    video = next((v for v in database["videos"] if v["id"] == video_id), {})
    preferred = [v for v in database["videos"] if video_source_priority(v.get("channel")) == 0]
    anchors = [r for r in source["entries"] if r.get("preferred_segment")
               and video in requested_halves(r, preferred)
               and r["verification_source"] == "observed_video_frame"]
    if (video_source_priority(video.get("channel")) != 0 or len(anchors) != 1
            or stamp >= (video.get("length_seconds") or 7200)):
        raise ValueError("Select the linked Marta half for exactly one requested goal and a time inside the recording")
    anchor, = anchors
    if not video.get("match_id"):
        if bindings is None or video_id in bindings:
            raise ValueError("An existing manual fixture decision needs a separate review")
        video["match_id"] = anchor["match_id"]
        bindings[video_id] = {"match_id": anchor["match_id"], "segment": video["segment"],
                              "reviewed_at": datetime.now(timezone.utc).date().isoformat(),
                              "review_reason": f"{reviewer} potwierdził spotkanie i moment gola w nagraniu Marty."}
    identity = {k: anchor[k] for k in ("match_id", "player_id", "minute")}
    identity["side"] = anchor.get("side", "bosch")
    if any(v["video_id"] == video_id and all(v[k] == x for k, x in identity.items())
           for v in validate(database, source)):
        return []
    return [{**identity, "video_id": video_id, "timestamp_seconds": stamp,
             "verification_source": "observed_video_frame", "verified_by": reviewer + " (GitHub)",
             "verified_at": datetime.now(timezone.utc).date().isoformat(),
             "review_notes": "Osoba sprawdzająca obejrzała akcję i podała czas nagrania w GitHub Actions."}]


def main() -> None:
    database = json.loads((ROOT / "docs/assets/data.json").read_text(encoding="utf-8"))
    channels = json.loads((ROOT / "data/video_channels.json").read_text(encoding="utf-8"))["channels"]
    source = json.loads(FILE.read_text(encoding="utf-8"))
    with TemporaryDirectory() as folder:
        failures = {}
        deadline = monotonic() + 240  # Preserve time for PLP, site validation and publication.
        @lru_cache(maxsize=3)
        def features(video_id, channel_id):
            if video_id in failures:
                raise ValueError(failures[video_id])
            remaining = deadline - monotonic()
            if remaining < 1:
                raise ValueError("Retry remaining recordings at the next sync")
            try:
                return download_features(Path(folder), video_id, channel_id, timeout=min(remaining, 150))
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                failures[video_id] = type(error).__name__
                raise

        @lru_cache(maxsize=3)
        def feed(channel_id):
            try:
                return channel_feed(channel_id)
            except (OSError, ET.ParseError):
                return {}  # One feed attempt per channel; keep saved public markers.

        updates_path = ROOT / "data/video_updates.json"
        updated_bindings = None
        manual = os.environ.get("REVIEWED_GOAL", "").strip()
        if manual:
            updates = json.loads(updates_path.read_text(encoding="utf-8"))
            bindings = dict(updates["manual_bindings"])
            added = []
            for item in manual.split(";"):
                added.extend(reviewed_time(database, {"entries": source["entries"] + added}, item,
                                           os.environ.get("GITHUB_ACTOR", ""), bindings))
            if bindings != updates["manual_bindings"]:
                updated_bindings = {**updates, "manual_bindings": bindings}
        else:
            configured = {video_source_priority(c["name"]): c["channel_id"] for c in channels
                          if c.get("channel_id") and video_source_priority(c["name"]) <= PLP}
            ids = {v["channel"]: configured[video_source_priority(v["channel"])] for v in database["videos"]
                   if video_source_priority(v.get("channel")) in configured}
            added = sync(database, source, ids, features, feed)
    if added:
        source["entries"].extend(added)
        validate(database, source)
        if updated_bindings:
            updates_path.write_text(json.dumps(updated_bindings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        FILE.write_text(json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
