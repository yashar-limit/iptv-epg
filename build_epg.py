#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
US IPTV EPG builder
===================

Downloads a free US XMLTV guide (epg.pw), keeps the channels listed in
channels.json, remaps them to iptv-org style ids (CNN.us, ESPN.us, ...) and
writes a clean XMLTV file plus a gzipped copy for hosting.

Usage:
    python3 build_epg.py                  # build output/us_epg.xml(.gz)
    python3 build_epg.py --refresh        # force re-download of the source
    python3 build_epg.py --days 3         # keep only the next 3 days
    python3 build_epg.py --all            # add every channel that auto-matches iptv-org
    python3 build_epg.py --source-file raw.xml   # build from a local XMLTV file
"""

import argparse
import gzip
import json
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(HERE, ".cache")
OUT_DIR = os.path.join(HERE, "output")

SOURCE_URL = "https://epg.pw/xmltv/epg_US.xml"
IPTV_ORG_CHANNELS = "https://iptv-org.github.io/api/channels.json"

CACHE_MAX_AGE = 12 * 3600  # seconds


# --------------------------------------------------------------------------
# helpers
# --------------------------------------------------------------------------
def log(msg):
    print(msg, file=sys.stderr, flush=True)


def download(url, dest, refresh=False):
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    if (
        not refresh
        and os.path.exists(dest)
        and time.time() - os.path.getmtime(dest) < CACHE_MAX_AGE
    ):
        log(f"using cached {dest}")
        return dest
    log(f"downloading {url} ...")
    tmp = dest + ".part"
    with urllib.request.urlopen(url, timeout=120) as r, open(tmp, "wb") as f:
        while True:
            chunk = r.read(1 << 20)
            if not chunk:
                break
            f.write(chunk)
    os.replace(tmp, dest)
    log(f"saved {dest} ({os.path.getsize(dest) / 1e6:.1f} MB)")
    return dest


def norm_name(s):
    """Normalise a channel name for fuzzy matching (--all mode)."""
    s = s.lower()
    s = re.sub(r"\([^)]*\)", " ", s)
    s = s.replace("&", " and ").replace("\u00f1", "n")
    s = re.sub(r"\b(hd|sd|fhd|uhd|4k|8k|hq)\b", " ", s)
    s = re.sub(r"\b(east|west|pacific|mountain|central)\b", " ", s)
    s = re.sub(r"\b(usa|us|national feed|national stream|feed|stream|channel)\b", " ", s)
    s = re.sub(r"([a-z])\s+(\d)", r"\1\2", s)  # "espn 2" -> "espn2"
    s = re.sub(r"[^a-z0-9]+", " ", s)
    return " ".join(s.split())


def utc_key(t):
    """'20261212183000 +0000' -> '20261212183000' (UTC, sortable)."""
    if not t:
        return ""
    parts = t.split()
    base = parts[0]
    off = parts[1] if len(parts) > 1 else "+0000"
    if off == "+0000":
        return base
    sign = -1 if off[0] == "+" else 1
    dt = datetime.strptime(base, "%Y%m%d%H%M%S") + sign * timedelta(
        hours=int(off[1:3]), minutes=int(off[3:5])
    )
    return dt.strftime("%Y%m%d%H%M%S")


def xmltv_time_to_dt(t):
    """XMLTV timestamp -> aware datetime (UTC)."""
    parts = t.split()
    dt = datetime.strptime(parts[0], "%Y%m%d%H%M%S").replace(tzinfo=timezone.utc)
    if len(parts) > 1:
        off = parts[1]
        delta = timedelta(hours=int(off[1:3]), minutes=int(off[3:5]))
        dt = dt - delta if off[0] == "+" else dt + delta
    return dt


# --------------------------------------------------------------------------
# channel config
# --------------------------------------------------------------------------
def load_targets(config_path):
    cfg = json.load(open(config_path, encoding="utf-8"))
    targets = []
    seen = set()
    for e in cfg["channels"]:
        tid = e["id"]
        if tid in seen:
            raise SystemExit(f"duplicate channel id in config: {tid}")
        seen.add(tid)
        targets.append(
            {
                "id": tid,
                "name": e["name"],
                "patterns": [re.compile(p) for p in e.get("match", [])],
                "norm": norm_name(e["name"]),
            }
        )
    return targets


def load_iptv_org_us():
    """Return list of (id, name) for US channels from iptv-org (--all mode)."""
    dest = os.path.join(CACHE_DIR, "iptv-org_channels.json")
    download(IPTV_ORG_CHANNELS, dest)
    data = json.load(open(dest, encoding="utf-8"))
    return [(c["id"], c["name"]) for c in data if c.get("country") == "US"]


# --------------------------------------------------------------------------
# matching
# --------------------------------------------------------------------------
def src_score(display_name, n_progs):
    """Prefer East feed, then plain, then West/Pacific; then more programmes."""
    d = display_name.lower()
    if "east" in d:
        pref = 3
    elif "west" in d or "pacific" in d:
        pref = 1
    else:
        pref = 2
    return (pref, n_progs)


def parse_source(path, targets, auto_map, days):
    """Stream the XMLTV source and collect matching channels/programmes.

    Returns (source_channels, source_matches, progs)
      source_channels: sid -> display name
      source_matches:  sid -> [target id, ...]
      progs:           sid -> [programme elements]
    """
    source_channels = {}
    source_matches = defaultdict(list)
    progs = defaultdict(list)
    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=days) if days else None
    pattern_targets = [t for t in targets if t["patterns"]]

    for _ev, el in ET.iterparse(path, events=("end",)):
        if el.tag == "channel":
            sid = el.get("id")
            name = el.findtext("display-name") or ""
            source_channels[sid] = name
            low = name.lower()
            hits = []
            for t in pattern_targets:
                if any(p.fullmatch(low) for p in t["patterns"]):
                    hits.append(t["id"])
            if auto_map:
                for tid in auto_map.get(norm_name(name), ()):
                    if tid not in hits:
                        hits.append(tid)
            if hits:
                source_matches[sid] = hits
            el.clear()
        elif el.tag == "programme":
            sid = el.get("channel")
            if sid in source_matches:
                el.tail = None
                if days:
                    start = el.get("start")
                    if start and not (now - timedelta(hours=2) <= xmltv_time_to_dt(start) <= horizon):
                        el.clear()
                        continue
                progs[sid].append(el)
            else:
                el.clear()
    return source_channels, source_matches, progs


def build_auto_map(targets, iptv_channels):
    """norm(name) -> set(iptv-org ids) for --all mode (ambiguous names skipped)."""
    by_norm = defaultdict(set)
    for cid, name in iptv_channels:
        by_norm[norm_name(name)].add(cid)
    target_ids = {t["id"] for t in targets}
    auto_map = {}
    for n, ids in by_norm.items():
        ids = {i for i in ids if i in target_ids}
        if len(ids) == 1:
            auto_map[n] = ids
    return auto_map


def add_all_targets(targets):
    """Extend the target list with every US channel from iptv-org (auto mode)."""
    iptv = load_iptv_org_us()
    have = {t["id"] for t in targets}
    for cid, name in iptv:
        if cid not in have:
            targets.append(
                {"id": cid, "name": name, "patterns": [], "norm": norm_name(name)}
            )
    return iptv


# --------------------------------------------------------------------------
# output
# --------------------------------------------------------------------------
def esc_time(t):
    return t


def write_xmltv(path, channels, programmes):
    """channels: [(id, name, alt_name)], programmes: [(id, element)] sorted."""
    with open(path, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write(
            '<tv generator-info-name="us-epg-builder" '
            'source-info-name="epg.pw" source-info-url="https://epg.pw">\n'
        )
        for cid, name, alt in channels:
            ce = ET.Element("channel", {"id": cid})
            ET.SubElement(ce, "display-name").text = name
            if alt and alt != name:
                ET.SubElement(ce, "display-name").text = alt
            f.write(ET.tostring(ce, encoding="unicode") + "\n")
        for _cid, el in programmes:
            f.write(ET.tostring(el, encoding="unicode") + "\n")
        f.write("</tv>\n")


def main():
    ap = argparse.ArgumentParser(description="Build a US IPTV XMLTV EPG.")
    ap.add_argument("--config", default=os.path.join(HERE, "channels.json"))
    ap.add_argument("--source-url", default=SOURCE_URL)
    ap.add_argument("--source-file", help="use a local XMLTV file instead of downloading")
    ap.add_argument("--out", default=os.path.join(OUT_DIR, "us_epg.xml"))
    ap.add_argument("--days", type=int, default=0, help="keep only the next N days")
    ap.add_argument("--all", action="store_true", help="add all auto-matched iptv-org channels")
    ap.add_argument("--refresh", action="store_true", help="force re-download")
    ap.add_argument("--no-gz", action="store_true", help="do not write the .gz copy")
    args = ap.parse_args()

    targets = load_targets(args.config)
    log(f"loaded {len(targets)} channels from {args.config}")

    auto_map = None
    if args.all:
        iptv = add_all_targets(targets)
        auto_map = build_auto_map(targets, iptv)
        log(f"--all: {len(targets)} targets, auto-map covers {len(auto_map)} names")

    if args.source_file:
        source = args.source_file
    else:
        source = download(
            args.source_url, os.path.join(CACHE_DIR, "epg_US.xml"), refresh=args.refresh
        )

    log("parsing source ...")
    source_channels, source_matches, progs = parse_source(
        source, targets, auto_map, args.days
    )
    log(
        f"source: {len(source_channels)} channels, {len(source_matches)} matched source feeds"
    )

    # pick one source feed per target
    candidates = defaultdict(list)
    for sid, tids in source_matches.items():
        for tid in tids:
            candidates[tid].append(sid)

    chosen = {}
    used = set()
    order = [t["id"] for t in targets]
    for tid in order:
        best = None
        for sid in candidates.get(tid, []):
            if sid in used:
                continue
            score = src_score(source_channels[sid], len(progs[sid]))
            if best is None or score > best[0]:
                best = (score, sid)
        if best:
            chosen[tid] = best[1]
            used.add(best[1])

    # assemble channels + programmes
    channels_out = []
    programmes_out = []
    seen_prog = set()
    report = []
    missing = []

    auto_missing = 0
    for t in targets:
        tid = t["id"]
        sid = chosen.get(tid)
        if not sid:
            missing.append(tid)
            if t["patterns"]:
                report.append(f"MISSING  {tid:28s} {t['name']}  (no source feed)")
            else:
                auto_missing += 1
            continue
        alt = source_channels[sid]
        plist = []
        for el in progs[sid]:
            start = el.get("start", "")
            key = (tid, start)
            if key in seen_prog:
                continue
            seen_prog.add(key)
            el.set("channel", tid)
            plist.append((utc_key(start), el))
        if not plist:
            missing.append(tid)
            if t["patterns"]:
                report.append(f"MISSING  {tid:28s} {t['name']}  (no programmes)")
            continue
        plist.sort(key=lambda x: x[0])
        channels_out.append((tid, t["name"], alt))
        programmes_out.extend((tid, el) for _, el in plist)
        report.append(f"OK       {tid:28s} <- {alt}  ({len(plist)} programmes)")

    # keep channels and programmes grouped per channel, channels first
    programmes_out.sort(key=lambda x: (x[0], utc_key(x[1].get("start", ""))))

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    write_xmltv(args.out, channels_out, programmes_out)
    log(f"wrote {args.out} ({os.path.getsize(args.out) / 1e6:.1f} MB)")

    if not args.no_gz:
        with open(args.out, "rb") as fin, gzip.open(args.out + ".gz", "wb", compresslevel=9) as fout:
            while True:
                chunk = fin.read(1 << 20)
                if not chunk:
                    break
                fout.write(chunk)
        log(f"wrote {args.out}.gz ({os.path.getsize(args.out + '.gz') / 1e6:.2f} MB)")

    report_path = os.path.join(os.path.dirname(os.path.abspath(args.out)), "mapping_report.txt")
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")
        if auto_missing:
            f.write(f"\n{auto_missing} auto-matched iptv-org channels had no source feed/programmes.\n")

    log(f"channels written: {len(channels_out)}  |  programmes: {len(programmes_out)}")
    if missing:
        shown = ", ".join(missing[:30])
        more = f" ... (+{len(missing) - 30} more)" if len(missing) > 30 else ""
        log(f"missing ({len(missing)}): {shown}{more}")


if __name__ == "__main__":
    main()
