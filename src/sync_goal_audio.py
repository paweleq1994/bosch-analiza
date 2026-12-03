"""Transfer opted-in PLP goal cues to Marta's recording of the same half."""
from __future__ import annotations

from datetime import datetime, timezone
from functools import lru_cache
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

import av
import numpy as np

from sync_videos import video_source_priority
from video_goal_evidence import (
    AUDIO_METHOD, AUDIO_OFFSETS, AUDIO_WINDOW_SECONDS, FILE, ROOT, VID, aligned_goal_time, validate,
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


def download_features(folder: Path, video_id: str, channel_id: str) -> np.ndarray:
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
    result = subprocess.run(command, capture_output=True, text=True, timeout=150)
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


def sync(database: dict, source: dict, channel_ids: dict, features) -> list[dict]:
    validate(database, source)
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
            reference = videos[ref["video_id"]]
            try:
                original = features(reference["id"], channel_ids[reference["channel"]])
                target = features(candidate["id"], channel_ids[candidate["channel"]])
                windows = match_windows(original, target, ref["timestamp_seconds"])
            except (OSError, ValueError, subprocess.SubprocessError) as error:
                print(f"::warning::Audio unavailable for {candidate['id']} ({error if isinstance(error, ValueError) else type(error).__name__}). Will retry.")
                continue
            timestamp = aligned_goal_time(windows)
            if timestamp is None:
                print(f"::warning::Ambiguous audio for {candidate['id']} and goal {ref['minute']}'. Keeping existing link.")
                continue
            added.append({
                **identity, "video_id": candidate["id"], "timestamp_seconds": timestamp,
                "verification_source": AUDIO_METHOD, "verified_by": "GitHub Actions — dopasowanie dźwięku",
                "verified_at": datetime.now(timezone.utc).date().isoformat(),
                "review_notes": "Moment akcji dopasowano do dźwięku tej samej bramki w obejrzanym nagraniu źródłowym.",
                "audio_alignment": {"reference_video_id": reference["id"],
                                    "reference_seconds": ref["timestamp_seconds"], "windows": windows},
            })
            print(f"Matched {candidate['id']} at {timestamp}s for goal {ref['minute']}'.")
            break
    return added


def main() -> None:
    database = json.loads((ROOT / "docs/assets/data.json").read_text(encoding="utf-8"))
    channels = json.loads((ROOT / "data/video_channels.json").read_text(encoding="utf-8"))["channels"]
    source = json.loads(FILE.read_text(encoding="utf-8"))
    with TemporaryDirectory() as folder:
        @lru_cache(maxsize=3)
        def features(video_id, channel_id):
            return download_features(Path(folder), video_id, channel_id)

        added = sync(database, source, {c["name"]: c.get("channel_id") for c in channels}, features)
    if added:
        source["entries"].extend(added)
        validate(database, source)
        FILE.write_text(json.dumps(source, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
