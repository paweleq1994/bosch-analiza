#!/usr/bin/env python3
"""Collect full public YouTube channel archives and link Bosch match videos.

Uses yt-dlp's metadata-only flat playlist, no video downloads or paid API.
Keeps prior verified links when YouTube fails.
"""
from __future__ import annotations
from datetime import date
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from indoor_goals import tracked_fixture
from urllib.parse import urlencode
from urllib.request import urlopen
import xml.etree.ElementTree as ET
from pathlib import Path
import json
import re
import subprocess
import sys
import unicodedata

ROOT=Path(__file__).resolve().parents[1]
SOURCES=ROOT/"data/video_channels.json"
OVERRIDES=ROOT/"data/video_updates.json"
SITE=ROOT/"docs/assets/data.json"
VIDEO_ID=re.compile(r"^[A-Za-z0-9_-]{11}$")
SCORE=re.compile(r"(?<!\d)(\d{1,2})\s*[:-]\s*(\d{1,2})(?!\d)")

def iso_date(value):
    text=str(value or "").replace("-", "")
    if not re.fullmatch(r"20\d{6}", text):return ""
    try:return date.fromisoformat(f"{text[:4]}-{text[4:6]}-{text[6:]}").isoformat()
    except ValueError:return ""

def validate_fixture_dates(videos, matches):
    """A recording cannot predate its fixture; allow one day for time zones."""
    fixtures = {str(match["id"]): match for match in matches}
    for video in videos:
        match = fixtures.get(str(video.get("match_id") or ""))
        uploaded = iso_date(video.get("date"))
        played = iso_date(match.get("date")) if match else ""
        if uploaded and played and (date.fromisoformat(played) - date.fromisoformat(uploaded)).days > 1:
            raise ValueError(f"Video {video.get('id')} was published before fixture {match['id']}")

def timecode_lines(description):
    return [line.strip() for line in (description or "").splitlines() if re.match(r"^\s*\d{1,2}:\d{2}", line)]


def video_metadata(video):
    """Use the existing Actions dependency for exact dates missing in flat lists."""
    if not VIDEO_ID.fullmatch(video["id"]):raise ValueError("Invalid video ID")
    command=["yt-dlp", "--skip-download", "--no-playlist", "--dump-single-json",
             "--ignore-no-formats-error", "--no-warnings", "--socket-timeout", "8",
             "https://www.youtube.com/watch?v="+video["id"]]
    run=subprocess.run(command,capture_output=True,text=True,timeout=35)
    if run.returncode:raise RuntimeError(run.stderr.strip()[-200:])
    raw=json.loads(run.stdout)
    if raw.get("id") != video["id"]:raise ValueError("Wrong video metadata")
    stamp=iso_date(raw.get("upload_date"))
    if not stamp:raise ValueError("No exact YouTube publication date")
    result={"date":stamp,"date_source":"youtube_upload_date"}
    if stamp >= "2026-12-03" and video_source_priority(video.get("channel")) <= PLP:
        lines = timecode_lines(raw.get("description"))
        if lines:
            result["goal_timecodes"] = lines
    if type(raw.get("duration")) in (int,float) and raw["duration"]>0:
        result["length_seconds"]=int(raw["duration"])
    return result

def refresh_metadata(snapshot, site, fetch=video_metadata):
    existing={v["id"]:dict(v) for v in site.get("videos",[])}
    for video in snapshot.get("videos",[]):
        existing[video["id"]]={**existing.get(video["id"],{}),**video}
    targets=[v for v in existing.values() if not iso_date(v.get("date")) and v.get("status")!="rejected"]
    targets=targets[:60]  # Retry remaining entries on the next hourly run.
    warnings=[]
    def inspect(video):
        try:return video["id"], fetch(video), None
        except Exception as error:return video["id"], None, f"{video['id']}: {type(error).__name__}: {error}"
    changed={}
    with ThreadPoolExecutor(max_workers=4) as pool:
        for pid, metadata, error in pool.map(inspect,targets):
            if error:warnings.append(error)
            elif metadata and iso_date(metadata.get("date")):
                changed[pid]={**existing[pid],**metadata,"date":iso_date(metadata["date"])}
    by_id={v["id"]:dict(v) for v in snapshot.get("videos",[])}
    by_id.update(changed)
    return {**snapshot,"videos":sorted(by_id.values(),key=lambda v:(v.get("date") or "",v["id"]))},warnings

def norm(value):
    txt=unicodedata.normalize("NFD",unescape(str(value or "")).lower())
    return re.sub(r"[^a-z0-9]+"," ","".join(c for c in txt if unicodedata.category(c)!="Mn")).strip()

MARTA, PIOTR, PLP, OTHER_CHANNEL = range(4)


def video_source_priority(channel):
    """Prefer Marta, then Piotr’s archive, then the official league broadcast."""
    name = norm(str(channel or "").replace("ł", "l").replace("Ł", "L"))
    return {"marta wnuszynska": MARTA, "piotr golabeski": PIOTR,
            "podlaska liga pilkarska": PLP}.get(name, OTHER_CHANNEL)

def score_in(title,match):
    pairs={(int(a),int(b)) for a,b in SCORE.findall(title)}
    return (match["gf"],match["ga"]) in pairs or (match["ga"],match["gf"]) in pairs

def opponent_in(title, opponent):
    t=norm(title);o=norm(opponent)
    # Ignore corporate/legal suffixes and generic locale terms for name variants.
    variants={o}
    variants.add(re.sub(r"\b(bialystok|s a|sp z o o)\b","",o).strip())
    if o=="biuro serwis kopiarki":variants.add("biuro serwis kopiarki")
    if o=="unibep s a":variants.add("unibep")
    return any(len(v)>=4 and re.search(r"(?<!\w)"+re.escape(v)+r"(?!\w)",t) for v in variants)

def is_scoreless_broadcast(video):
    return video_source_priority(video.get("channel")) == PLP and not SCORE.search(video["title"])


def match_video(video,matches):
    """Match uniquely using Bosch, result, opponent and official team aliases."""
    if video.get("status") in {"ignored", "rejected"} or video.get("review_category") in {"outside_plp", "possible_plp_tournament"}:
        return None
    title = video["title"]
    normalized_title = norm(title)
    if "bosch" not in normalized_title or re.search(r"\b(superpuchar|super cup)\b", normalized_title):
        return None

    # PLP appends the round and season after a pipe. Compare both teams,
    # including reserve team suffixes such as "II", before looking at dates.
    if is_scoreless_broadcast(video):
        uploaded = iso_date(video.get("date"))
        def teams(label):
            parts = re.split(r"\s+vs?\.?\s+", label, flags=re.I)
            return sorted(map(norm, parts)) if len(parts) == 2 else []
        names = teams(title.partition("|")[0])
        linked = [m for m in matches if video.get("id") in m.get("summary_video_ids", ())]
        if not names or len(linked) > 1 or (not linked and not uploaded):
            return None
        pool = linked or [m for m in matches if tracked_fixture(m)]
        candidates = [m for m in pool if names == teams(m.get("match", ""))
                      and (not uploaded or abs((date.fromisoformat(uploaded) - date.fromisoformat(m["date"])).days) <= 1)]
        return str(candidates[0]["id"]) if len(candidates) == 1 else None

    aliases = {}
    for match in matches:
        team_id = str(match.get("opponent_id") or "")
        if team_id:
            aliases.setdefault(team_id, set()).add(match["opponent"])

    candidates = [
        match for match in matches
        if score_in(title, match) and any(
            opponent_in(title, name)
            for name in aliases.get(str(match.get("opponent_id") or ""), {match["opponent"]})
        )
    ]
    # A unique score/name is insufficient when the upload contradicts its
    # season. Delayed archival uploads remain available for manual review.
    raw_date = str(video.get("date") or "").replace("-", "")
    if len(raw_date) == 8 and raw_date.isdigit() and raw_date.startswith("20"):
        try:
            upload_date = date.fromisoformat(
                raw_date[:4] + "-" + raw_date[4:6] + "-" + raw_date[6:]
            )
            nearby = [
                match for match in candidates
                if not match.get("date") or -1 <= (upload_date - date.fromisoformat(match["date"])).days <= 21
            ]
            if len(nearby) == 1:
                return str(nearby[0]["id"])
            return None
        except ValueError:
            pass

    if len(candidates) == 1:
        return str(candidates[0]["id"])

    return None

def video_segment(title):
    title = norm(title)
    if re.search(r"\b(?:(?:ii|2) po|(?:2nd|second) half\b)", title):
        return "II połowa"
    if re.search(r"\b(?:(?:i|1) po|(?:1st|first) half\b)", title):
        return "I połowa"
    return ""


def channel_feed(channel_id):
    """Recent public uploads include exact dates and the uploader's own description."""
    if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}", channel_id):
        raise ValueError("Invalid channel ID")
    with urlopen(f"https://www.youtube.com/feeds/videos.xml?channel_id={channel_id}", timeout=12) as response:
        root = ET.fromstring(response.read(2_000_000))
    uploads = {}
    for entry in root.findall("{*}entry"):
        vid = entry.findtext("{*}videoId", "")
        if entry.findtext("{*}channelId") == channel_id and VIDEO_ID.fullmatch(vid):
            uploads[vid] = {
                "title": entry.findtext("{*}title", ""),
                "date": iso_date(entry.findtext("{*}published", "")[:10]),
                "description": entry.findtext("{*}group/{*}description", ""),
            }
    return uploads


def list_channel(source):
    channel_id=source.get("channel_id")
    tab=source.get("tab", "videos")
    if tab not in ("videos", "streams"):raise ValueError("invalid channel tab")
    if channel_id:
        if not re.fullmatch(r"UC[A-Za-z0-9_-]{22}",channel_id):raise ValueError("invalid channel ID")
        url=f"https://www.youtube.com/channel/{channel_id}/{tab}"
    else:
        handle=source["handle"].lstrip("@")
        if not re.fullmatch(r"[A-Za-z0-9_.-]+",handle):raise ValueError("invalid handle")
        url=f"https://www.youtube.com/@{handle}/{tab}"
    command=["yt-dlp","--flat-playlist","--dump-single-json",
             "--no-warnings","--socket-timeout","12",url]
    recent = {}
    if channel_id and video_source_priority(source["name"]) <= PLP:
        try:
            recent = channel_feed(channel_id)
            print(f"Public YouTube feed: {len(recent)} recent {source['name']} uploads with publication metadata.")
        except (OSError, ET.ParseError) as error:
            print(f"{source['name']} feed unavailable ({type(error).__name__}). Checking the complete channel archive.")
    try:
        run=subprocess.run(command,capture_output=True,text=True,timeout=120)
        if run.returncode:raise RuntimeError(run.stderr.strip()[-500:] or "yt-dlp unavailable")
        entries=json.loads(run.stdout).get("entries") or []
    except (OSError, subprocess.SubprocessError, RuntimeError, ValueError):
        if not recent:
            raise
        entries=[]
    by_id={v.get("id"):v for v in entries}
    for vid, info in recent.items():
        if video_source_priority(source["name"]) == PLP and vid not in by_id and info["date"] < "2026-12-03":
            continue
        by_id[vid]={**by_id.get(vid, {}), "id":vid, "title":info["title"], "upload_date":info["date"]}
        if info["date"] >= "2026-12-03":
            lines = timecode_lines(info["description"])
            by_id[vid]["goal_timecodes"] = lines
    entries=by_id.values()
    return [{"id":str(v.get("id") or ""),"title":v.get("title") or "",
             "url":"https://www.youtube.com/watch?v="+str(v.get("id") or ""),
             "date":iso_date(v.get("upload_date")),"channel":source["name"],"segment":video_segment(v.get("title")),
             **({"goal_timecodes":v["goal_timecodes"]} if v.get("goal_timecodes") else {}),
             "match_id":None,"status":"needs_review"} for v in entries
            if VIDEO_ID.fullmatch(str(v.get("id") or ""))
            and (not source.get("title_contains") or norm(source["title_contains"]) in norm(v.get("title")))]

def summary_broadcast(video_id):
    """Verify a PLP summary link even when it is absent from the channel listing."""
    if not VIDEO_ID.fullmatch(video_id):
        raise ValueError("Invalid video ID")
    url = "https://www.youtube.com/watch?v=" + video_id
    query = urlencode({"url": url, "format": "json"})
    with urlopen("https://www.youtube.com/oembed?" + query, timeout=10) as response:
        info = json.load(response)
    if not isinstance(info, dict) or not isinstance(info.get("title"), str):
        raise ValueError("Missing video title")
    if video_source_priority(info.get("author_name")) != PLP:
        return None
    return {"id": video_id, "title": info["title"], "url": url, "channel": info["author_name"],
            "date": "", "segment": "", "match_id": None, "status": "needs_review"}


def sync(sources,previous,site,archives):
    existing={v["id"]:dict(v) for v in previous.get("videos",[]) if v.get("id")}
    archived={v["id"] for v in site.get("videos",[]) if v.get("id")}
    matches=site.get("matches") or []
    # Reconcile all archived years, not just the latest Orlik season.
    total_new=0; warnings=[]
    for source in sources:
        try:videos=archives(source)
        except Exception as exc:
            warnings.append(f"{source['name']}: {type(exc).__name__}: {exc}")
            continue
        for index,v in enumerate(videos):
            if v["id"] in existing or v["id"] in archived:
                old=existing.get(v["id"]) or next(row for row in site["videos"] if row["id"]==v["id"])
                # Preserve reviewed bindings while filling missing metadata.
                if iso_date(v.get("date")):
                    existing[v["id"]]={**old,"date":iso_date(v["date"]), **({"goal_timecodes":v["goal_timecodes"]} if v.get("goal_timecodes") else {})}
                continue
            target=match_video(v,matches)
            if target:
                v["match_id"]=target;v["status"]="matched_auto"
            existing[v["id"]]=v
            total_new+=1
    summary_ids = {vid for m in matches for vid in m.get("summary_video_ids", ())}
    known_ids = existing.keys() | archived | previous.get("manual_bindings", {}).keys()
    for vid in sorted(summary_ids - known_ids):
        try:
            video = summary_broadcast(vid)
        except (OSError, ValueError, KeyError) as error:
            warnings.append(f"PLP summary {vid}: {error}")
            continue
        if video and match_video(video, matches):
            existing[vid] = video
            total_new += 1
    # Re-evaluate unassigned videos against every known official season safely.
    for v in existing.values():
        if v["id"] in previous.get("manual_bindings", {}):
            continue
        if v.get("status")=="needs_review":
            candidate=match_video(v,matches)
            if candidate:
                v["match_id"]=candidate;v["status"]="matched_auto"
    return {"videos":sorted(existing.values(),key=lambda v:(v.get("date") or "",v["id"])),
            "manual_bindings":previous.get("manual_bindings",{})},total_new,warnings

def reconcile_recordings(updated, fixtures):
    by_id = {str(m["id"]): m for m in fixtures}
    for video in updated["videos"]:
        if video["id"] in updated["manual_bindings"] or video.get("status") not in {"needs_review", "matched_auto"}:
            continue
        # A flat playlist often omits the date. Decide only after the metadata
        # lookup, with fixtures discovered in this very same synchronization.
        video["segment"] = video.get("segment") or video_segment(video["title"])
        broadcast = is_scoreless_broadcast(video)
        target = match_video(video, fixtures) if iso_date(video.get("date")) or broadcast else None
        fixture = by_id.get(target, {})
        if broadcast and video["id"] in fixture.get("summary_video_ids", ()):
            video["segment"] = video["segment"] or "Transmisja PLP"
            video["verification_source"] = fixture["event_link"]
        elif broadcast:
            video.pop("verification_source", None)
        video.update(match_id=target, status="matched_auto" if target else "needs_review")


def main():
    sources=json.loads(SOURCES.read_text(encoding="utf-8")).get("channels",[])
    previous=json.loads(OVERRIDES.read_text(encoding="utf-8")) if OVERRIDES.exists() else {"videos":[]}
    site=json.loads(SITE.read_text(encoding="utf-8"))
    league = json.loads((ROOT / "data/league_updates.json").read_text(encoding="utf-8"))
    fixtures = {str(m["id"]): m for m in [*site["matches"], *league["matches"]]}
    site["matches"] = list(fixtures.values())
    updated,count,warnings=sync(sources,previous,site,list_channel)
    updated,metadata_warnings=refresh_metadata(updated,site)
    reconcile_recordings(updated, site["matches"])
    warnings.extend(metadata_warnings)
    for warning in warnings:print("Video source warning:",warning,file=sys.stderr)
    out=json.dumps(updated,ensure_ascii=False,indent=2)+"\n"
    if not OVERRIDES.exists() or out!=OVERRIDES.read_text(encoding="utf-8"):OVERRIDES.write_text(out,encoding="utf-8")
    print(f"Video scan: {count} discovered, {len(warnings)} warnings")

if __name__=="__main__":main()
