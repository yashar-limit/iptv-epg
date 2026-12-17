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
import copy
import gzip
import json
import os
import re
import sys
import time
import unicodedata
import urllib.request
import xml.etree.ElementTree as ET
from collections import defaultdict
from datetime import datetime, timedelta, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE_DIR = os.path.join(HERE, ".cache")
OUT_DIR = os.path.join(HERE, "output")

SOURCE_URL = "https://epg.pw/xmltv/epg_US.xml"
IPTV_ORG_CHANNELS = "https://iptv-org.github.io/api/channels.json"
IPTV_ORG_US_M3U = "https://iptv-org.github.io/iptv/countries/us.m3u"
IPTV_ORG_LOGOS = "https://iptv-org.github.io/api/logos.json"
TVLOGOS_REPO = "https://api.github.com/repos/tv-logo/tv-logos/contents/countries/"
TVLOGOS_RAW = "https://raw.githubusercontent.com/tv-logo/tv-logos/main/countries/"
TVLOGOS_FOLDERS = {  # suffix -> folder in the tv-logos repository
    "us": "united-states",
    "uk": "united-kingdom",
    "ca": "canada",
    "it": "italy",
}
# unified CBS network eye (white on transparent - visible on dark player themes);
# tv-logos has no plain cbs file, and playlist/api logos for CBS are often wrong locals
CBS_EYE_URL = (
    "https://raw.githubusercontent.com/tv-logo/tv-logos/main/countries/"
    "united-states/cbs-logo-white-us.png"
)
# unified network logos (tv-logos/playlist sources for these are wrong or blank)
METV_LOGO_URL = (
    "https://thumb.wikimedia.org/wikipedia/commons/thumb/b/b9/"
    "MeTV_logo_2014.svg/500px-MeTV_logo_2014.svg.png"
)
ION_LOGO_URL = (
    "https://raw.githubusercontent.com/tv-logo/tv-logos/main/countries/"
    "united-states/ion-television-us.png"
)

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
    last_err = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(url, timeout=180) as r, open(tmp, "wb") as f:
                while True:
                    chunk = r.read(1 << 20)
                    if not chunk:
                        break
                    f.write(chunk)
            break
        except Exception as e:  # noqa: BLE001 - retry transient network errors
            last_err = e
            log(f"download attempt {attempt + 1} failed ({e}); retrying...")
            time.sleep(5)
    else:
        raise last_err
    os.replace(tmp, dest)
    log(f"saved {dest} ({os.path.getsize(dest) / 1e6:.1f} MB)")
    return dest


ABBREVIATIONS = {
    "skysp": "sky sports",
    "sp": "sports",
    "sport": "sports",
    "mainev": "main event",
    "ev": "event",
    "fball": "football",
    "buzzer": "buzzr",
}

# rule "source name is a prefix of target name" only makes sense for
# national networks with local affiliates (NBC -> "NBC - EL PASO KTSM")
AFFILIATE_PREFIXES = {
    "abc",
    "cbs",
    "nbc",
    "fox",
    "cw",
    "pbs",
    "ion",
    "metv",
    "cozi tv",
    "grit",
    "bounce",
    "telemundo",
    "univision",
    "unimas",
}


def norm_name(s):
    """Normalise a channel name for fuzzy matching (--all mode)."""
    s = re.sub(r"([a-z0-9])([A-Z])", r"\1 \2", s)  # camelCase: truTV -> tru TV, SkySpMainEv -> Sky Sp Main Ev
    s = unicodedata.normalize("NFKD", s.lower())
    s = "".join(c for c in s if not unicodedata.combining(c))  # accents: Réseau -> reseau
    s = re.sub(r"^[^|]{1,24}\|\s*", "", s)  # "GOLF UK | SKY SPORTS GOLF" -> "SKY SPORTS GOLF"
    s = re.sub(
        r"^(us|ca|uk|gb|de|tr|ir|fr|au|nl|ru|pl|gr|ar|br|mx|in|pk|se|no|dk|fi|es|it|ch|at|be|pt)"
        r"\s*[:|\-\u2022]\s*",
        "",
        s,
    )
    s = s.replace("(", " ").replace(")", " ")
    s = s.replace("&", " and ").replace("\u00f1", "n")
    s = re.sub(r"\+\s*(\d+)", r" plus \1 ", s)  # "+1" and "+" -> plus token
    s = s.replace("'", " ")  # F'ball -> f ball
    s = s.replace("reseau des sports", "rds")
    s = re.sub(r"\s+", " ", s)
    for a, b in (
        ("skysp", "sky sports"),
        ("mainev", "main event"),
        ("fball", "football"),
        ("buzzer", "buzzr"),
        ("fxm", "fx movie"),
        # Great American Media rebrands: GAC -> GAC Family -> Great American Family;
        # GAC Living (ex-Ride TV) -> Great American Faith & Living
        ("great american country", "great american family"),
        ("gac family", "great american family"),
        ("gac living", "great american faith and living"),
        ("great american living", "great american faith and living"),
        # Hallmark Movies & Mysteries was rebranded Hallmark Mystery (2024)
        ("hallmark movies and mysteries", "hallmark mystery"),
        ("hallmark movies mysteries", "hallmark mystery"),
        ("me tv", "metv"),  # source feed name "Me TV Network"
        ("lmn", "lifetime movie"),  # source feed name "LMN HD"
        ("uptv", "up"),  # source feed name "UPtv"
    ):
        s = s.replace(a, b)
    s = re.sub(r"\b(hd|sd|fhd|uhd|4k|8k|hq)\b", " ", s)
    s = re.sub(r"\b(east|west|pacific|mountain|central)\b", " ", s)
    s = re.sub(r"\b(usa|us|national feed|national stream|feed|stream|channel)\b", " ", s)
    toks = re.findall(r"[a-z]+|\d+", s)
    # merge a single-letter token with the next word (f + ball -> fball), expand abbreviations
    merged = []
    i = 0
    while i < len(toks):
        t = toks[i]
        if len(t) == 1 and t.isalpha() and i + 1 < len(toks) and toks[i + 1].isalpha():
            t += toks[i + 1]
            i += 1
        merged.extend(ABBREVIATIONS.get(t, t).split())
        i += 1
    toks = merged
    # strip glued suffixes (reelzchannel -> reelz)
    toks = [re.sub(r"(channel|television)$", "", t) if len(t) > 8 else t for t in toks]
    # merge numeric tokens with neighbours (espn 2 -> espn2, 5 usa -> 5usa)
    out = []
    for t in toks:
        if t.isdigit() and out:
            out[-1] += t
        elif out and out[-1].isdigit() and t.isalpha():
            out[-1] += t
        else:
            out.append(t)
    toks = out
    while toks and toks[-1] in ("tv", "television", "channel", "network"):
        toks.pop()
    return " ".join(toks)


QUALITY_TOKENS = {"hd", "fhd", "uhd", "sd", "4k", "8k", "hq"}
FEED_TOKENS = {"east", "west", "pacific", "central", "mountain"}
COUNTRY_TOKENS = {"us", "uk", "ca", "gb", "de", "tr", "ir", "fr", "au", "nl", "ru", "pl"}


def slug_variants(name):
    """Channel name -> candidate tv-logos file slugs (without the country suffix)."""
    n = unicodedata.normalize("NFKD", name.lower())
    n = "".join(c for c in n if not unicodedata.combining(c))
    n = n.replace("&", " and ")
    n = re.sub(r"[^a-z0-9]+", " ", n).strip()
    toks = [t for t in n.split() if t not in QUALITY_TOKENS]
    out = []

    def add(t):
        s = "-".join(t)
        if s and s not in out:
            out.append(s)

    add(toks)
    core = list(toks)
    while core and core[-1] in FEED_TOKENS:  # "TNT EAST" -> "TNT"
        core.pop()
        add(core)
    if core and core[0] in COUNTRY_TOKENS:
        add(core[1:])
    if core and core[0] == "the":
        add(core[1:])
    for drop in ("channel", "network", "television", "tv"):
        if core and core[-1] == drop:
            add(core[:-1])
    return out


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


def shift_xmltv_time(t, hours):
    """Shift an XMLTV timestamp by a number of hours, keeping its offset."""
    if not t or not hours:
        return t
    parts = t.split()
    dt = datetime.strptime(parts[0], "%Y%m%d%H%M%S") + timedelta(hours=hours)
    out = dt.strftime("%Y%m%d%H%M%S")
    if len(parts) > 1:
        out += " " + parts[1]
    return out


# fixed-slot shows used to detect a channel's time offset (true UTC time)
ANCHOR_SLOTS = [
    ("bbc news at ten", 22 * 60),
    ("bbc news at six", 18 * 60),
    ("bbc news at one", 13 * 60),
    ("the one show", 19 * 60),
    ("morning live", 9 * 60 + 30),
    ("eastenders", 19 * 60 + 30),
    ("emmerdale", 19 * 60),
    ("coronation street", 20 * 60),
    ("good morning britain", 6 * 60),
    ("loose women", 12 * 60 + 30),
    ("countdown", 14 * 60 + 10),
    # US shows are listed in UTC: ET (UTC-5 in winter) + 5 hours
    ("jimmy kimmel", 4 * 60 + 35),
    ("the tonight show", 4 * 60 + 34),
    ("late show", 4 * 60 + 35),
    ("nightly news", 23 * 60 + 30),
    ("world news tonight", 23 * 60 + 30),
    ("cbs evening news", 23 * 60 + 30),
    ("good morning america", 12 * 60),
    ("today show", 12 * 60),
    ("cbs mornings", 12 * 60),
    ("the daily show", 4 * 60),
    ("saturday night live", 4 * 60 + 30),
]


def estimate_time_corrections(progs):
    """Per-channel extra hour shift, from fixed-slot show titles.

    Assumes the global offset was already applied and the channel's raw
    offset is one of +8, 0 or -8 hours.
    """
    from statistics import median

    corr = {}
    for sid, els in progs.items():
        residuals = []
        for el in els:
            start = el.get("start")
            title = (el.findtext("title") or "").lower()
            if not start:
                continue
            mins = int(start[8:10]) * 60 + int(start[10:12])
            for kw, true in ANCHOR_SLOTS:
                if kw in title:
                    residuals.append(((mins - true + 720) % 1440 - 720) / 60)
                    break
        if len(residuals) < 2:
            continue
        med = median(residuals)
        # plausible raw offset o in {+8, 0, -8}: residual should be o - 8
        o = min((8, 0, -8), key=lambda o: abs(((med - (o - 8) + 12) % 24) - 12))
        extra = 8 - o
        if extra:
            corr[sid] = extra
    return corr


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
                "logo": e.get("logo"),
                "patterns": [re.compile(p) for p in e.get("match", [])],
                "norm": norm_name(e["name"]),
            }
        )
    return targets


def load_iptv_org_channels():
    """Return the full iptv-org channel list (id, name, country)."""
    dest = os.path.join(CACHE_DIR, "iptv-org_channels.json")
    download(IPTV_ORG_CHANNELS, dest)
    return json.load(open(dest, encoding="utf-8"))


def load_iptv_org_us():
    """Return list of (id, name) for US channels from iptv-org (--all mode)."""
    return [(c["id"], c["name"]) for c in load_iptv_org_channels() if c.get("country") == "US"]


def unique_slug(name, seen):
    base = re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-") or "channel"
    slug = base
    i = 2
    while slug in seen:
        slug = f"{base}-{i}"
        i += 1
    return slug


def local_playlist(path_or_url):
    """Return a local path for a playlist file or URL."""
    if path_or_url.startswith(("http://", "https://")):
        return download(path_or_url, os.path.join(CACHE_DIR, "playlist.m3u"))
    return path_or_url


def entry_tid(e, seen):
    """Playlist entry -> target id, assigning unique slugs in file order.

    Returns (tid, is_new) where is_new is False for repeated tvg-ids.
    """
    primary = e["tvg_name"] or e["name"]
    if not primary:
        return None, False
    tid = e["tvg_id"] or unique_slug(primary, seen)
    is_new = tid not in seen
    seen.add(tid)
    return tid, is_new


def parse_playlist(path_or_url, group_re=None):
    """Parse an M3U/M3U8 playlist into a list of channel entries."""
    path = local_playlist(path_or_url)
    entries = []
    pending = None
    with open(path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if line.startswith("#EXTINF:"):
                after = re.sub(r"^\s*-?\d+(?:\.\d+)?", "", line[len("#EXTINF:"):])
                attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', after))
                group = attrs.get("group-title", "")
                if group_re and not group_re.search(group):
                    pending = None
                    continue
                m = re.match(r'^\s*(?:[\w-]+="[^"]*"\s*)*,(.*)$', after)
                name = m.group(1).strip() if m else attrs.get("tvg-name", "")
                pending = {
                    "tvg_id": attrs.get("tvg-id", ""),
                    "tvg_name": attrs.get("tvg-name", ""),
                    "tvg_logo": attrs.get("tvg-logo", ""),
                    "group": group,
                    "name": name,
                }
            elif line and not line.startswith("#") and pending is not None:
                pending["url"] = line
                entries.append(pending)
                pending = None
    return entries


def build_playlist_targets(entries, iptv_names):
    """Turn playlist entries into EPG targets keyed by the playlist's own tvg-id.

    Returns (targets, auto_map, joined_map, stripped_map): exact norm map plus
    lower-priority variants (tokens joined, digits stripped).
    """
    targets = []
    norm_map = defaultdict(list)
    joined_map = defaultdict(list)
    stripped_map = defaultdict(list)
    seen_ids = set()
    for e in entries:
        primary = e["tvg_name"] or e["name"]
        tid, is_new = entry_tid(e, seen_ids)
        if not tid or not is_new:
            continue

        candidates = []
        if e["tvg_id"]:
            base = e["tvg_id"].split("@")[0]
            if base in iptv_names:
                candidates.append(iptv_names[base])
        for n in (e["tvg_name"], e["name"]):
            if n:
                candidates.append(n)
        norms = []
        for n in candidates:
            nn = norm_name(n)
            if nn and nn not in norms:
                norms.append(nn)
        if not norms:
            continue
        alt_names = []
        for n in (e["tvg_name"], e["name"]):
            if n and n != primary and n not in alt_names:
                alt_names.append(n)
        grp = e.get("group", "").upper()
        country = "us" if grp.startswith("US") else "uk" if grp.startswith("UK") else "ca" if grp.startswith("CA") else "it" if grp.startswith("IT") else None
        if not country:  # e.g. "GOLF US | GOLF CHANNEL", or Italian tvit groups
            toks = re.findall(r"[A-Z]+", primary.upper())[:3]
            country = next(
                (v for k, v in (("US", "us"), ("GB", "uk"), ("UK", "uk"), ("CA", "ca")) if k in toks),
                None,
            )
        if not country and (
            e.get("group", "").lower()
            in ("rai", "mediaset", "discovery", "antena", "sportitalia", "sky", "la7", "regionali", "protv")
            or re.search(r"\b(RAI|CANALE|RETE|MEDIAS|ITALIA|LA7)\b", primary.upper())
        ):
            country = "it"
        targets.append(
            {
                "id": tid,
                "name": primary,
                "alt_names": alt_names,
                "country": country,
                "logo": None,  # manual logo (channels.json); playlist logo is low priority
                "playlist_logo": e["tvg_logo"] or None,
                "patterns": [],
                "norm": norms[0],
                "norms": norms,
            }
        )
        for nn in norms:
            norm_map[nn].append(tid)
            joined_map["".join(nn.split())].append(tid)
            stripped = " ".join(re.sub(r"\d+", " ", nn).split())
            if stripped and stripped != nn:
                stripped_map[stripped].append(tid)
    return targets, dict(norm_map), dict(joined_map), dict(stripped_map)


# --------------------------------------------------------------------------
# channel logos (picons)
# --------------------------------------------------------------------------
def load_logo_sources():
    """Load logo indexes: tv-logos files, playlist logos, iptv-org logos."""
    tv_index = {}  # (slug, country suffix) -> url
    for suffix, folder in TVLOGOS_FOLDERS.items():
        try:
            dest = download(
                TVLOGOS_REPO + folder, os.path.join(CACHE_DIR, f"tvlogos-{suffix}.json")
            )
            data = json.load(open(dest, encoding="utf-8"))
            for x in data:
                fname = x.get("name", "")
                if not fname.endswith(".png"):
                    continue
                slug = fname[:-4]
                if slug.endswith("-" + suffix):
                    slug = slug[: -len(suffix) - 1]
                url = TVLOGOS_RAW + folder + "/" + fname
                tv_index[(slug, suffix)] = url
                # also index quality/hz-stripped variants ("fox-business-hz" -> "fox-business")
                stripped = slug
                for q in ("-hd", "-fhd", "-sd", "-uhd", "-4k", "-hz"):
                    if stripped.endswith(q):
                        stripped = stripped[: -len(q)]
                if stripped != slug:
                    tv_index.setdefault((stripped, suffix), url)
        except Exception as e:  # noqa: BLE001 - logos are optional
            log(f"warning: tv-logos {suffix} index unavailable: {e}")
    log(f"tv-logos: {len(tv_index)} logos (US/UK/CA)")

    m3u_logos = {}
    try:
        dest = download(IPTV_ORG_US_M3U, os.path.join(CACHE_DIR, "us.m3u"))
        best = {}
        for line in open(dest, encoding="utf-8", errors="ignore"):
            m = re.search(r'tvg-id="([^"]+)" tvg-logo="([^"]+)"', line)
            if not m:
                continue
            tid, logo = m.group(1), m.group(2)
            cid, _, feed = tid.partition("@")
            score = 3 if not feed else (2 if feed.lower() in ("east", "hd", "sd") else 1)
            if cid not in best or score > best[cid][0]:
                best[cid] = (score, logo)
        m3u_logos = {k: v[1] for k, v in best.items()}
    except Exception as e:  # noqa: BLE001
        log(f"warning: playlist logos unavailable: {e}")

    api_logos = {}
    try:
        dest = download(IPTV_ORG_LOGOS, os.path.join(CACHE_DIR, "logos.json"))
        best = {}
        for l in json.load(open(dest, encoding="utf-8")):
            cid = l.get("channel")
            if not cid or not l.get("url"):
                continue
            score = (
                bool(l.get("in_use")),
                l.get("format") == "PNG",
                (l.get("width") or 0) * (l.get("height") or 0),
            )
            if cid not in best or score > best[cid][0]:
                best[cid] = (score, l["url"])
        api_logos = {k: v[1] for k, v in best.items()}
    except Exception as e:  # noqa: BLE001
        log(f"warning: iptv-org logos unavailable: {e}")

    return tv_index, m3u_logos, api_logos


def id_slug_variants(iid):
    """iptv-org id (e.g. FoxNewsChannel.us, ESPN2.us) -> tv-logos slug variants."""
    if not iid:
        return []
    base = iid.split("@")[0].split(".")[0]
    parts = re.findall(r"[A-Z]+(?=[A-Z][a-z])|[A-Z][a-z]+|[a-z]+|\d+", base)
    toks = [p.lower() for p in parts]
    out = []

    def add(t):
        s = "-".join(t)
        if s and s not in out:
            out.append(s)

    add(toks)
    add(["".join(toks)])
    for drop in ("channel", "network", "television", "tv"):
        if toks and toks[-1] == drop:
            add(toks[:-1])
    return out


def resolve_logo_candidates(target, tv_index, m3u_logos, api_logos, iptv_id_by_norm=None):
    """Ordered picon candidates: manual > tv-logos > playlist logo > iptv-org api."""
    out = []
    custom = target.get("logo")  # manual logo from channels.json only
    if custom:
        if custom.startswith("http"):
            out.append(custom)
        else:
            m = re.match(r"^(.*)-(us|uk|ca)\.png$", custom)
            out.append(TVLOGOS_RAW + TVLOGOS_FOLDERS[m.group(2) if m else "us"] + "/" + custom)
    # CBS network channels (main + affiliates) share one unified eye logo;
    # CBS News / CBS Sports sub-brands keep their own logos
    _toks = norm_name(target["name"]).split()
    if _toks and _toks[0] == "cbs" and (len(_toks) == 1 or _toks[1] not in ("sports", "news")):
        out.append(CBS_EYE_URL)
    # MeTV / ION network channels likewise use their official network logos
    # (source logos for these are a wrong foreign channel / blank placeholder);
    # MeTV Toons/Plus and ION Mystery/Plus are separate brands, excluded
    _raw_up = target["name"].upper()
    if (
        re.search(r"\bMETV\b", _raw_up)
        and "TOONS" not in _raw_up
        and "PLUS" not in _raw_up
    ):
        out.append(METV_LOGO_URL)
    if _toks and _toks[0] == "ion" and (len(_toks) == 1 or _toks[1] not in ("mystery", "plus")):
        out.append(ION_LOGO_URL)
    country = target.get("country")
    suffixes = ([country] if country else []) + [s for s in TVLOGOS_FOLDERS if s != country]

    def tv_hit(slugs):
        for slug in slugs:
            hit = next((tv_index[(slug, s)] for s in suffixes if (slug, s) in tv_index), None)
            if hit:
                return hit
        return None

    hit = None
    for nm in [target["name"]] + target.get("alt_names", []):
        hit = tv_hit(slug_variants(nm))
        if hit:
            break
    if not hit and iptv_id_by_norm:
        for nm in [target["name"]] + target.get("alt_names", []):
            iid = iptv_id_by_norm.get(norm_name(nm))
            if iid:
                hit = tv_hit(id_slug_variants(iid))
            if hit:
                break
    if not hit:  # local affiliates ("NBC - EL PASO KTSM") get the network logo
        for nm in [target["name"]] + target.get("alt_names", []):
            toks = norm_name(nm).split()
            if toks and toks[0] in AFFILIATE_PREFIXES:
                hit = tv_hit([toks[0]])
            if hit:
                break
    if hit:
        out.append(hit)
    # the playlist's own tvg-logo is often a shared/generic or dead image: low priority
    if target.get("playlist_logo"):
        out.append(target["playlist_logo"])
    # bridge the channel name to an iptv-org id for playlist/api logos
    if iptv_id_by_norm:
        for nm in [target["name"]] + target.get("alt_names", []):
            iid = iptv_id_by_norm.get(norm_name(nm))
            if iid:
                for extra in (m3u_logos.get(iid), api_logos.get(iid)):
                    if extra:
                        out.append(extra)
                break
    for extra in (m3u_logos.get(target["id"]), api_logos.get(target["id"])):
        if extra:
            out.append(extra)
    seen = set()
    return [u for u in out if not (u in seen or seen.add(u))]


PICON_CANVAS = 512  # uniform square canvas for every channel logo
PICON_PADDING = 28  # safe margin so logos never overflow the frame


def fetch_image_png(url, timeout=15):
    """Download an image, normalise it onto a uniform square canvas, return PNG bytes.

    The logo is trimmed (transparent borders removed), scaled to fit inside
    the canvas with padding and centred - so every picon has the same size
    and aspect, whatever the source was. Returns None if not a real image.
    """
    import hashlib
    import io

    from PIL import Image

    cache_dir = os.path.join(CACHE_DIR, "picon_src")
    cpath = os.path.join(cache_dir, hashlib.md5(url.encode()).hexdigest() + ".png")
    if os.path.exists(cpath):
        try:
            with open(cpath, "rb") as fh:
                return fh.read()
        except Exception:  # noqa: BLE001
            pass
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = r.read()
        im = Image.open(io.BytesIO(data))
        im.load()
        if im.mode != "RGBA":
            im = im.convert("RGBA")
        bbox = im.getchannel("A").getbbox()
        if bbox:
            im = im.crop(bbox)
        inner = PICON_CANVAS - 2 * PICON_PADDING
        im.thumbnail((inner, inner), Image.LANCZOS)
        canvas = Image.new("RGBA", (PICON_CANVAS, PICON_CANVAS), (0, 0, 0, 0))
        canvas.alpha_composite(
            im, ((PICON_CANVAS - im.width) // 2, (PICON_CANVAS - im.height) // 2)
        )
        buf = io.BytesIO()
        canvas.save(buf, "PNG", optimize=True)
        out = buf.getvalue()
        try:
            os.makedirs(cache_dir, exist_ok=True)
            with open(cpath, "wb") as fh:
                fh.write(out)
        except Exception:  # noqa: BLE001
            pass
        return out
    except Exception:  # noqa: BLE001 - broken logo is not fatal
        return None


def make_picon(name, path, width=PICON_CANVAS, height=PICON_CANVAS):
    """Render a generated name picon in the same style as real logos.

    Transparent background, big white bold text sized to fill the frame
    (with the same padding as normalised logos), centred - so generated
    picons are indistinguishable in layout from re-hosted real logos.
    """
    from PIL import Image, ImageDraw, ImageFont

    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    text = re.sub(r"^(US|CA|UK|GB|IR)\s*[:\-\u2022|]\s*", "", name, flags=re.I).strip() or name
    text = re.sub(r"\s+(FHD|UHD|HD|SD|4K)$", "", text, flags=re.I)
    text = re.sub(r"\s+", " ", text).upper()
    max_w = width - 2 * PICON_PADDING
    max_h = height - 2 * PICON_PADDING
    font_path = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"

    def wrap(words, f):
        out, line = [], ""
        for w in words:
            while draw.textlength(w, font=f) > max_w and len(w) > 1:
                lo, hi = 1, len(w)
                while lo < hi:
                    mid = (lo + hi + 1) // 2
                    if draw.textlength(w[:mid], font=f) <= max_w:
                        lo = mid
                    else:
                        hi = mid - 1
                out.append(w[:lo])
                w = w[lo:]
            test = (line + " " + w).strip()
            if draw.textlength(test, font=f) <= max_w or not line:
                line = test
            else:
                out.append(line)
                line = w
        if line:
            out.append(line)
        return out

    font = lines = None
    line_h = 0
    for size in range(180, 19, -2):
        f = ImageFont.truetype(font_path, size)
        wrapped = wrap(text.split(), f)
        lh = int(size * 1.15)
        if (
            len(wrapped) <= 3
            and lh * len(wrapped) <= max_h
            and all(draw.textlength(x, font=f) <= max_w for x in wrapped)
        ):
            font, lines, line_h = f, wrapped, lh
            break
    if font is None:  # very long name: smallest size, hard-wrapped
        font = ImageFont.truetype(font_path, 20)
        lines = wrap(text.split(), font)
        line_h = 24
    y = (height - line_h * len(lines)) / 2
    for line in lines:
        tw = draw.textlength(line, font=font)
        draw.text(((width - tw) / 2, y), line, font=font, fill=(255, 255, 255, 255))
        y += line_h
    img.save(path, "PNG", optimize=True)


_GLASS_BASE = None


def _glass_base(size=PICON_CANVAS):
    """Uniform frosted-glass tile background (cached)."""
    global _GLASS_BASE
    if _GLASS_BASE is not None:
        return _GLASS_BASE
    from PIL import Image, ImageDraw, ImageFilter

    strip = Image.new("RGBA", (1, size))
    top, bot = (56, 64, 80, 242), (22, 26, 36, 242)
    for y in range(size):
        t = y / (size - 1)
        strip.putpixel((0, y), tuple(int(top[i] + (bot[i] - top[i]) * t) for i in range(4)))
    grad = strip.resize((size, size))
    inset = 6
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        [inset, inset, size - inset, size - inset], radius=64, fill=255
    )
    base = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    base.paste(grad, (0, 0), mask)
    sheen = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(sheen).ellipse(
        [-size * 0.35, -size * 0.45, size * 0.75, size * 0.35], fill=(255, 255, 255, 52)
    )
    base.alpha_composite(sheen.filter(ImageFilter.GaussianBlur(45)))
    clipped = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    clipped.paste(base, (0, 0), mask)
    ImageDraw.Draw(clipped).rounded_rectangle(
        [inset, inset, size - inset, size - inset],
        radius=64,
        outline=(255, 255, 255, 110),
        width=3,
    )
    _GLASS_BASE = clipped
    return clipped


def glassify_picon(path, inner=None):
    """Re-render one picon file onto the uniform glass tile.

    The logo is scaled to fill the tile (upscaling small sources up to 2.5x)
    so every channel reads clearly at small list sizes, like the ABC badge.
    """
    from PIL import Image

    im = Image.open(path).convert("RGBA")
    bbox = im.getchannel("A").getbbox()
    if bbox:
        im = im.crop(bbox)
    size = PICON_CANVAS
    if inner is None:
        inner = size - 2 * (6 + 18)  # logo fills ~91% of the frame
    scale = min(inner / im.width, inner / im.height, 2.5)
    if scale != 1.0:
        im = im.resize(
            (max(1, round(im.width * scale)), max(1, round(im.height * scale))),
            Image.LANCZOS,
        )
    tile = _glass_base(size).copy()
    tile.alpha_composite(im, ((size - im.width) // 2, (size - im.height) // 2))
    tile.save(path, "PNG", optimize=True)


def check_icon(url, timeout=8):
    """Check a logo URL: 'ok' (serves an image), 'dead' (refused/4xx) or 'unknown' (timeout)."""
    import socket
    import urllib.error

    for method in ("HEAD", "GET"):
        try:
            req = urllib.request.Request(
                url, method=method, headers={"User-Agent": "Mozilla/5.0"}
            )
            with urllib.request.urlopen(req, timeout=timeout) as r:
                ct = (r.headers.get("Content-Type") or "").lower()
                if r.status == 200 and ("image" in ct or "octet-stream" in ct):
                    return "ok"
                if method == "GET" or ct:
                    return "dead"
        except urllib.error.HTTPError:
            return "dead"
        except (socket.timeout, TimeoutError):
            return "unknown"
        except Exception:  # noqa: BLE001 - DNS/connection errors mean dead
            continue
    return "dead"


# --------------------------------------------------------------------------
# matching
# --------------------------------------------------------------------------
def src_score(display_name, n_progs, country_match=0):
    """Prefer East feed, then plain, then West/Pacific; then country; then programmes."""
    d = display_name.lower()
    if "east" in d:
        pref = 3
    elif "west" in d or "pacific" in d:
        pref = 1
    else:
        pref = 2
    return (pref, country_match, n_progs)


def source_country(path):
    base = os.path.basename(path).lower()
    if "tvit" in base or base == "list.xml":  # tvit Italian EPG (list.xml)
        return "it"
    m = re.search(r"epg_([A-Z]{2})\.xml", os.path.basename(path))
    return {"US": "us", "GB": "uk", "CA": "ca", "IT": "it"}.get(m.group(1)) if m else None


def parse_source(
    path,
    targets,
    auto_map,
    days,
    prefix_match=False,
    alias_norms=None,
    curated_targets=None,
    time_offset=0.0,
    per_channel_fix=False,
    joined_map=None,
    stripped_map=None,
):
    """Stream the XMLTV source and collect matching channels/programmes.

    Returns (source_channels, source_matches, progs, match_prio)
      source_channels: sid -> display name
      source_matches:  sid -> [target id, ...]
      progs:           sid -> [programme elements]
      match_prio:      (sid, target id) -> 0 exact / 1 playlist name shorter / 2 source name shorter
    """
    source_channels = {}
    source_matches = {}
    match_prio = {}
    progs = defaultdict(list)
    now = datetime.now(timezone.utc)
    horizon = now + timedelta(days=days) if days else None
    pattern_targets = [t for t in targets if t["patterns"]]
    tnorms = [(t["norm"], t["id"]) for t in targets if t.get("norm")]
    # indexes for the extra fuzzy rules (playlist mode only)
    cs_index = defaultdict(list)  # callsign -> [tid]
    first_idx = defaultdict(list)  # single-token norm -> [tid]
    prefix_words_by3 = defaultdict(list)  # first 3 chars -> [(single-token norm>=6, tid)]
    norm_tokens = {}  # tid -> set(tokens of primary norm)
    token_idx = defaultdict(set)  # token -> {tid}
    for t in targets:
        tid = t["id"]
        for nm in [t["name"]] + t.get("alt_names", []):
            for cs in set(re.findall(r"\b[KW][A-Z]{3,4}\b", nm.upper())):
                if tid not in cs_index[cs]:
                    cs_index[cs].append(tid)
        toks = (t.get("norm") or "").split()
        if len(toks) == 1:
            first_idx[toks[0]].append(tid)
            if len(toks[0]) >= 6:
                prefix_words_by3[toks[0][:3]].append((toks[0], tid))
        elif len(toks) >= 2:
            norm_tokens[tid] = set(toks)
            for tok in set(toks):
                token_idx[tok].add(tid)
    resolved = False

    def resolve():
        nonlocal resolved
        resolved = True
        for sid, name in source_channels.items():
            low = name.lower()
            hits = []
            prio = {}
            for t in pattern_targets:
                if any(p.fullmatch(low) for p in t["patterns"]):
                    hits.append(t["id"])
                    prio[t["id"]] = 0
            if auto_map:
                for tid in auto_map.get(norm_name(name), ()):
                    if tid not in prio:
                        hits.append(tid)
                        prio[tid] = 0
                # bridge curated ids to their iptv-org name (HGTV -> Home and Garden...)
                if alias_norms and curated_targets:
                    for t in curated_targets:
                        if not any(p.fullmatch(low) for p in t["patterns"]):
                            continue
                        an = alias_norms.get(t["id"])
                        if an:
                            for t2 in auto_map.get(an, ()):
                                if t2 not in prio:
                                    hits.append(t2)
                                    prio[t2] = 0
            if prefix_match:
                n = norm_name(name)

                def add_hit(tid_, p):
                    if tid_ not in prio:
                        hits.append(tid_)
                        prio[tid_] = p
                    elif p < prio[tid_]:
                        prio[tid_] = p

                # target name is a prefix of the source name ("fox news" -> "fox news channel")
                # only for multi-word targets: "itv" must not swallow "itv be"
                shorter = [
                    (len(t), tid)
                    for t, tid in tnorms
                    if tid not in prio and " " in t and n.startswith(t + " ")
                ]
                if shorter:
                    longest = max(x[0] for x in shorter)
                    for ln, tid in shorter:
                        if ln == longest:
                            hits.append(tid)
                            prio[tid] = 1
                # source name is a prefix of the target name ("nbc" -> "nbc el paso ktsm")
                if n in AFFILIATE_PREFIXES:
                    for t, tid in tnorms:
                        if tid not in prio and t.startswith(n + " "):
                            hits.append(tid)
                            prio[tid] = 2
                # joined-tokens variant ("city tv toronto" / "citytv toronto",
                # "aspire" / source "aspi re" from ASPiRE)
                joined_key = "".join(n.split())
                if joined_map:
                    for tid in joined_map.get(joined_key, ()):
                        add_hit(tid, 1)
                if auto_map:
                    for tid in auto_map.get(joined_key, ()):
                        add_hit(tid, 1)
                # digit-stripped variant ("itv1 plus1" / "itv plus")
                sk = " ".join(re.sub(r"\d+", " ", n).split())
                if stripped_map:
                    for tid in stripped_map.get(sk, ()):
                        add_hit(tid, 2)
                if auto_map:
                    for tid in auto_map.get(sk, ()):
                        add_hit(tid, 2)
                # callsign match ("FOX - ATLANTA GA WAGA" -> source "WAGA-DT")
                for tok in set(re.findall(r"[A-Z0-9]+", name.upper())):
                    cs = None
                    if re.fullmatch(r"[KW][A-Z]{3,4}", tok):
                        cs = tok
                    elif re.fullmatch(r"[KW][A-Z]{3,4}DT", tok):
                        cs = tok[:-2]
                    if cs:
                        for tid in cs_index.get(cs, ()):
                            add_hit(tid, 1)
                # single-word target equals source first token ("tbn" -> "TBN Inspire")
                if n:
                    for tid in first_idx.get(n.split()[0], ()):
                        add_hit(tid, 2)
                # source tokens are a subset of target tokens
                # ("sky premiere" -> "sky cinema premiere"); last resort only
                if not hits:
                    src_set = set(n.split())
                    if len(src_set) >= 2:
                        cand = set()
                        for tok in src_set:
                            cand |= token_idx.get(tok, set())
                        for tid in cand:
                            if src_set <= norm_tokens.get(tid, set()):
                                add_hit(tid, 3)
                # single-word brand is a prefix of the joined source name
                # ("brazzers" -> "BraZZers TV Plus" joined "brazzerstvplus")
                if not hits:
                    sj = "".join(n.split())
                    for wnorm, tid in prefix_words_by3.get(sj[:3], ()):
                        if sj.startswith(wnorm) and sj != wnorm:
                            add_hit(tid, 3)
            if hits:
                source_matches[sid] = hits
                for tid in hits:
                    match_prio[(sid, tid)] = prio[tid]

    for _ev, el in ET.iterparse(path, events=("end",)):
        if el.tag == "channel":
            sid = el.get("id")
            source_channels[sid] = el.findtext("display-name") or ""
            el.clear()
        elif el.tag == "programme":
            if not resolved:
                resolve()
            sid = el.get("channel")
            if sid in source_matches:
                el.tail = None
                if time_offset:
                    el.set("start", shift_xmltv_time(el.get("start"), time_offset))
                    el.set("stop", shift_xmltv_time(el.get("stop"), time_offset))
                if days:
                    start = el.get("start")
                    if start and not (now - timedelta(hours=2) <= xmltv_time_to_dt(start) <= horizon):
                        el.clear()
                        continue
                progs[sid].append(el)
            else:
                el.clear()
    if not resolved:
        resolve()
    if time_offset == -8.0 and per_channel_fix:
        corr = estimate_time_corrections(progs)
        for sid, extra in corr.items():
            for el in progs[sid]:
                el.set("start", shift_xmltv_time(el.get("start"), extra))
                el.set("stop", shift_xmltv_time(el.get("stop"), extra))
        if corr:
            log(f"  per-channel time corrections: {len(corr)} channels")
    return source_channels, source_matches, progs, match_prio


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


def normalize_group(g):
    """Normalise a group-title: NBSP -> space, collapse whitespace, strip."""
    return re.sub(r"\s+", " ", g.replace("\xa0", " ")).strip()


FRENCH_CA_MARKERS = (
    "RDS", "LCN", "TVA", "ICI", "ADDIK", "CANAL VIE", "EVASION", "PRISE",
    "SUPER ECRAN", "SUPER ÉCRAN", "CINEPOP", "TELETOON", "TÉLÉTOON",
    "TELEQUEBEC", "TÉLÉ-QUÉBEC", "TELE QUEBEC", "METEO", "MÉTÉO",
    "TELEMAGINO", "TÉLÉMAGINO", "NOOVOO", "Z TV",
)


def categorize_group(group, name):
    """Map a playlist group to a cleaner category for players like IPTVnator.

    Keeps the existing country buckets but splits national feeds from local
    affiliates, gathers sports-event feeds and VOD movie groups, and pulls
    French-language Canadian channels out of the general Canada bucket.
    """
    g = normalize_group(group)
    up = name.upper()
    if g.startswith("GOLF"):
        if "GOLF UK" in up:
            return "UK • SPORT"
        if "GOLF CA" in up:
            return "CA • SPORT"
        return "US • SPORT"
    if g in ("UK • VISION", "UK • CINEMA", "UK • THRILLER"):
        return "UK • Movies (VOD)"
    if g == "US • MOVIES - CINEMA":
        return "US • Movies (VOD)"
    if "EVENT" in g:
        if g.startswith("UK") or "EFL" in g or "EPL" in g:
            return "UK • Sports Events"
        return "US • Sports Events"
    if g == "UK • DOKU":
        return "UK • Documentary"
    if g in ("UK • SKY SPORT", "UK • SPORT", "UK • TNT SPORT"):
        return "UK • SPORT"
    m = re.match(r"^US • (ABC|CBS|NBC|FOX|CW & PBS)$", g)
    if m:
        is_local = re.search(r"\b[KW][A-Z]{3,4}\b", up) or re.match(
            r"^(ABC|CBS|NBC|FOX|CW)\s*-\s", up
        )
        if is_local:
            return f"US • {m.group(1)} Local"
        return "US • Networks"
    if g == "CA • CANADA" and (
        any(k in up for k in FRENCH_CA_MARKERS) or re.search(r"[ÉÈÀ]", up)
    ):
        return "CA • Français"
    it_titles = {
        "rai": "IT • Rai",
        "mediaset": "IT • Mediaset",
        "discovery": "IT • Discovery",
        "antena": "IT • Antena",
        "sportitalia": "IT • Sportitalia",
        "sky": "IT • Sky",
        "la7": "IT • La7",
        "regionali": "IT • Regionali",
        "protv": "IT • ProTV",
    }
    if g.lower() in it_titles:
        return it_titles[g.lower()]
    return g


def _fix_extinf_line(line, tid, logo, set_id):
    """Set tvg-id/tvg-logo on an #EXTINF line; return (line, logo_changed)."""
    changed = False
    if set_id and tid:
        if 'tvg-id="' in line:
            line = re.sub(
                r'tvg-id="[^"]*"', lambda _m: f'tvg-id="{tid}"', line, count=1
            )
        else:
            line = re.sub(
                r"^(#EXTINF:-?\d+(?:\.\d+)?)",
                lambda m: f'{m.group(1)} tvg-id="{tid}"',
                line,
                count=1,
            )
    if logo:
        if 'tvg-logo="' in line:
            new = re.sub(
                r'tvg-logo="[^"]*"', lambda _m: f'tvg-logo="{logo}"', line, count=1
            )
        else:
            new = re.sub(
                r"^(#EXTINF:-?\d+(?:\.\d+)?)",
                lambda m: f'{m.group(1)} tvg-logo="{logo}"',
                line,
                count=1,
            )
        changed = new != line
        line = new
    return line, changed


def write_fixed_playlist(src_path, dst_path, logo_by_tid, group_re=None, trim=False):
    """Copy the playlist, replacing tvg-logo with working logos where known.

    With trim=True only entries matching group_re are kept (lightweight file
    that players can actually load), group titles are normalised and entries
    are emitted grouped contiguously; entry ids are assigned in the same
    order as in parse_playlist so they match the EPG ids.
    """
    seen = set()
    changed = 0
    keep = True
    blocks = []  # trim mode: (normalised group, [lines])
    cur = None
    header = None
    if os.path.abspath(src_path) == os.path.abspath(dst_path):
        # in-place rewrite: read everything first so truncation cannot clobber the source
        with open(src_path, encoding="utf-8", errors="ignore") as fin:
            src_lines = fin.readlines()
    else:
        src_lines = None
    with open(src_path, encoding="utf-8", errors="ignore") as fin, open(
        dst_path, "w", encoding="utf-8"
    ) as fout:
        for line in src_lines if src_lines is not None else fin:
            if line.startswith("#EXTM3U"):
                if trim:
                    header = line
                else:
                    fout.write(line)
                continue
            if line.startswith("#EXTINF:"):
                if trim and cur is not None:
                    blocks.append(cur)
                    cur = None
                after = re.sub(r"^\s*-?\d+(?:\.\d+)?", "", line[len("#EXTINF:"):])
                attrs = dict(re.findall(r'([\w-]+)="([^"]*)"', after))
                group = attrs.get("group-title", "")
                matched = not group_re or bool(group_re.search(group))
                keep = matched or not trim
                if matched:
                    m = re.match(r'^\s*(?:[\w-]+="[^"]*"\s*)*,(.*)$', after)
                    name = (m.group(1) if m else attrs.get("tvg-name", "")).strip()
                    e = {
                        "tvg_id": attrs.get("tvg-id", ""),
                        "tvg_name": attrs.get("tvg-name", ""),
                        "name": name,
                    }
                    tid, _ = entry_tid(e, seen)
                    logo = logo_by_tid.get(tid) if tid else None
                    line, did = _fix_extinf_line(
                        line, tid, logo, bool(tid and tid in logo_by_tid)
                    )
                    changed += int(did)
                    if trim:
                        ng = categorize_group(group, name)
                        if 'group-title="' in line:
                            line = re.sub(
                                r'group-title="[^"]*"',
                                lambda _m: f'group-title="{ng}"',
                                line,
                                count=1,
                            )
                        cur = (ng, [line])
                        continue
            if trim:
                if cur is not None:
                    cur[1].append(line)
            elif keep:
                fout.write(line)
        if trim:
            if cur is not None:
                blocks.append(cur)
            fout.write(header or "#EXTM3U\n")
            order, grouped = [], {}
            for g, lines in blocks:
                if g not in grouped:
                    grouped[g] = []
                    order.append(g)
                grouped[g].extend(lines)
            for g in order:
                fout.writelines(grouped[g])
    return changed


def split_playlist_by_group(src_path, out_dir):
    """Split a playlist file into one .m3u per group-title category.

    Returns {group: (path, entry_count)}. Channel ids/logosin the entries
    are preserved, so every split file works with the same EPG.
    """
    blocks = []
    cur = None
    with open(src_path, encoding="utf-8", errors="ignore") as f:
        for line in f:
            if line.startswith("#EXTINF"):
                if cur is not None:
                    blocks.append(cur)
                m = re.search(r'group-title="([^"]*)"', line)
                cur = [m.group(1) if m else "", [line]]
            elif cur is not None and not line.startswith("#EXTM3U"):
                cur[1].append(line)
    if cur is not None:
        blocks.append(cur)

    def slug(g):
        s = unicodedata.normalize("NFKD", g.lower())
        s = "".join(c for c in s if not unicodedata.combining(c))
        return re.sub(r"[^a-z0-9]+", "-", s).strip("-") or "uncategorized"

    os.makedirs(out_dir, exist_ok=True)
    counts = {}
    handles = {}
    try:
        for g, lines in blocks:
            if g not in handles:
                path = os.path.join(out_dir, slug(g) + ".m3u")
                fh = open(path, "w", encoding="utf-8")
                fh.write("#EXTM3U\n")
                handles[g] = (fh, path)
                counts[g] = [path, 0]
            fh, _path = handles[g]
            fh.writelines(lines)
            counts[g][1] += 1
    finally:
        for fh, _path in handles.values():
            fh.close()
    return {g: (p, n) for g, (p, n) in counts.items()}


def write_xmltv(path, channels, programmes):
    """channels: [(id, [display names], logo)], programmes: [(id, element)] sorted."""
    with open(path, "w", encoding="utf-8") as f:
        f.write('<?xml version="1.0" encoding="UTF-8"?>\n')
        f.write(
            '<tv generator-info-name="us-epg-builder" '
            'source-info-name="epg.pw" source-info-url="https://epg.pw">\n'
        )
        for cid, names, logo in channels:
            ce = ET.Element("channel", {"id": cid})
            for name in names:
                ET.SubElement(ce, "display-name").text = name
            if logo:
                ET.SubElement(ce, "icon", {"src": logo})
            f.write(ET.tostring(ce, encoding="unicode") + "\n")
        for _cid, el in programmes:
            f.write(ET.tostring(el, encoding="unicode") + "\n")
        f.write("</tv>\n")


def main():
    ap = argparse.ArgumentParser(description="Build a US IPTV XMLTV EPG.")
    ap.add_argument("--config", default=os.path.join(HERE, "channels.json"))
    ap.add_argument(
        "--source-url",
        action="append",
        metavar="URL",
        help="XMLTV source URL; repeat for several sources (default: epg.pw US)",
    )
    ap.add_argument("--source-file", help="use a local XMLTV file instead of downloading")
    ap.add_argument("--out", default=None)
    ap.add_argument("--days", type=int, default=0, help="keep only the next N days")
    ap.add_argument(
        "--time-offset",
        type=float,
        default=-8.0,
        help="shift programme times by N hours; epg.pw data is +8h ahead, so the "
        "default is -8 (use 0 for an already correct XMLTV)",
    )
    ap.add_argument("--all", action="store_true", help="add all auto-matched iptv-org channels")
    ap.add_argument(
        "--playlist",
        metavar="FILE_OR_URL",
        help="build EPG for every channel of an M3U playlist, keyed by its tvg-id",
    )
    ap.add_argument(
        "--group",
        metavar="REGEX",
        help="only keep playlist entries whose group-title matches this regex",
    )
    ap.add_argument("--refresh", action="store_true", help="force re-download")
    ap.add_argument("--no-gz", action="store_true", help="do not write the .gz copy")
    ap.add_argument("--no-icons", action="store_true", help="do not add channel logos (picons)")
    ap.add_argument(
        "--no-icon-check",
        action="store_true",
        help="do not verify logo URLs (checking is on by default in playlist mode)",
    )
    ap.add_argument(
        "--picon-base-url",
        metavar="URL",
        help="public URL of a picons directory; channels without a logo get a "
        "generated name picon there (e.g. https://user.github.io/repo/picons/)",
    )
    ap.add_argument(
        "--fix-playlist",
        action="store_true",
        help="also write a copy of the playlist with working tvg-logo values",
    )
    ap.add_argument(
        "--trim-playlist",
        action="store_true",
        help="with --fix-playlist: keep only entries matching --group "
        "(small file that players can load fast)",
    )
    args = ap.parse_args()
    if args.all and args.playlist:
        ap.error("--all and --playlist cannot be combined")
    if not args.out:
        args.out = os.path.join(
            OUT_DIR, "us_epg_playlist.xml" if args.playlist else "us_epg.xml"
        )

    tv_index, m3u_logos, api_logos = (set(), {}, {})
    if not args.no_icons:
        tv_index, m3u_logos, api_logos = load_logo_sources()

    auto_map = None
    joined_map = None
    stripped_map = None
    alias_norms = None
    curated_targets = None
    group_re = None
    pl_path = None
    if args.playlist:
        group_re = re.compile(args.group, re.I) if args.group else None
        pl_path = local_playlist(args.playlist)
        entries = parse_playlist(pl_path, group_re)
        iptv_list = load_iptv_org_channels()
        iptv_names = {c["id"]: c["name"] for c in iptv_list}
        iptv_id_by_norm = {}
        for c in iptv_list:
            iptv_id_by_norm.setdefault(norm_name(c["name"]), c["id"])
        targets, auto_map, joined_map, stripped_map = build_playlist_targets(
            entries, iptv_names
        )
        if os.path.exists(args.config):
            curated_targets = load_targets(args.config)
            alias_norms = {
                t["id"]: t["norm"] for t in curated_targets if t["id"] in iptv_names
            }
        log(
            f"playlist: {len(entries)} entries -> {len(targets)} targets, "
            f"auto-map covers {len(auto_map)} names"
        )
    else:
        targets = load_targets(args.config)
        log(f"loaded {len(targets)} channels from {args.config}")
        if args.all:
            iptv = add_all_targets(targets)
            auto_map = build_auto_map(targets, iptv)
            log(f"--all: {len(targets)} targets, auto-map covers {len(auto_map)} names")

    if args.source_file:
        source_list = [args.source_file]
    else:
        source_list = []
        for u in args.source_url or [SOURCE_URL]:
            dest = os.path.join(
                CACHE_DIR, os.path.basename(u.split("?")[0]) or "source.xml"
            )
            source_list.append(download(u, dest, refresh=args.refresh))

    log(f"parsing {len(source_list)} source(s) ...")
    src_channels = {}  # (source index, source channel id) -> display name
    src_progs = {}  # (source index, source channel id) -> [programme elements]
    candidates = defaultdict(list)  # target id -> [(source index, source channel id)]
    match_prio = {}  # (source index, source channel id, target id) -> priority
    for si, src in enumerate(source_list):
        log(f"source {si + 1}/{len(source_list)}: {os.path.basename(src)}")
        sc, sm, pr, mp = parse_source(
            src,
            targets,
            auto_map,
            args.days,
            prefix_match=bool(args.playlist),
            alias_norms=alias_norms,
            curated_targets=curated_targets,
            # tvit (Italy) times are already correct UTC - no -8h shift
            time_offset=(
                0.0 if source_country(src) == "it" else args.time_offset
            ),
            # multi-timezone countries (US/CA) have legitimately different local
            # schedules; only single-timezone sources (GB) are safe to auto-fix
            per_channel_fix="GB" in os.path.basename(src).upper(),
            joined_map=joined_map,
            stripped_map=stripped_map,
        )
        for sid, name in sc.items():
            src_channels[(si, sid)] = name
        for sid, els in pr.items():
            src_progs[(si, sid)] = els
        for sid, tids in sm.items():
            for tid in tids:
                candidates[tid].append((si, sid))
        for (sid, tid), p in mp.items():
            match_prio[(si, sid, tid)] = p
        log(f"  {len(sc)} channels, {len(sm)} matched source feeds")

    # pick one source feed per target
    chosen = {}
    used = set()
    allow_reuse = bool(args.playlist)  # several playlist ids may share one feed
    for t in targets:
        tid = t["id"]
        cands = candidates.get(tid, [])
        if not cands:
            continue
        best_prio = min(match_prio.get((si, sid, tid), 9) for si, sid in cands)
        best = None
        for si, sid in cands:
            if match_prio.get((si, sid, tid), 9) != best_prio:
                continue
            if (si, sid) in used and not allow_reuse:
                continue
            country_match = int(
                bool(t.get("country")) and source_country(source_list[si]) == t["country"]
            )
            score = src_score(
                src_channels.get((si, sid), ""), len(src_progs.get((si, sid), [])), country_match
            )
            if best is None or score > best[0]:
                best = (score, (si, sid))
        if best:
            chosen[tid] = best[1]
            used.add(best[1])

    # assemble channels + programmes
    channels_meta = []  # (target id, [display names], [logo candidates])
    programmes_out = []
    seen_prog = set()
    report = []
    missing = []

    auto_missing = 0
    report_all_missing = bool(args.playlist)
    for t in targets:
        tid = t["id"]
        key = chosen.get(tid)
        if not key:
            missing.append(tid)
            if t["patterns"] or report_all_missing:
                report.append(f"MISSING  {tid:28s} {t['name']}  (no source feed)")
            else:
                auto_missing += 1
            continue
        alt = src_channels[key]
        src_label = os.path.basename(source_list[key[0]])
        plist = []
        for el in src_progs.get(key, []):
            start = el.get("start", "")
            key = (tid, start)
            if key in seen_prog:
                continue
            seen_prog.add(key)
            if allow_reuse:
                el = copy.deepcopy(el)
            el.set("channel", tid)
            plist.append((utc_key(start), el))
        if not plist:
            missing.append(tid)
            if t["patterns"] or report_all_missing:
                report.append(f"MISSING  {tid:28s} {t['name']}  (no programmes)")
            continue
        plist.sort(key=lambda x: x[0])
        names = [t["name"]] + t.get("alt_names", [])
        if not args.playlist and alt and alt not in names:
            names.append(alt)  # US curated mode: source name helps name matching
        cands = []
        if not args.no_icons:
            cands = resolve_logo_candidates(
                t,
                tv_index,
                m3u_logos,
                api_logos,
                iptv_id_by_norm if args.playlist else None,
            )
        channels_meta.append((tid, names, cands))
        programmes_out.extend((tid, el) for _, el in plist)
        report.append(
            f"OK       {tid:28s} <- [{src_label}] {alt}  ({len(plist)} programmes)"
        )

    # verify logo URLs once per unique URL and keep the first working one
    logo_ok = {}
    if not args.no_icons:
        urls = sorted({u for _, _, cands in channels_meta for u in cands})
        check_icons = bool(args.playlist) and not args.no_icon_check
        if check_icons and urls:
            log(f"checking {len(urls)} logo URLs ...")
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=16) as ex:
                logo_ok = dict(zip(urls, ex.map(check_icon, urls)))
            good = sum(1 for v in logo_ok.values() if v == "ok")
            dead = sum(1 for v in logo_ok.values() if v == "dead")
            log(f"logo URLs: {good} OK, {dead} dead, {len(urls) - good - dead} unknown")
        else:
            logo_ok = {u: "ok" for u in urls}

    picon_dir = None
    if args.picon_base_url:
        picon_dir = os.path.join(os.path.dirname(os.path.abspath(args.out)), "picons")
        os.makedirs(picon_dir, exist_ok=True)

    # demote generic placeholder images shared by many channels
    from collections import Counter as _Counter

    _first = _Counter()
    for _tid, _names, cands in channels_meta:
        _fp = next((u for u in cands if logo_ok.get(u) in ("ok", "unknown")), None)
        if _fp:
            _first[_fp] += 1
    overused = {
        u
        for u, n in _first.items()
        if n >= 8 and "tv-logo/tv-logos" not in u
    }
    if overused:
        log(f"generic shared logos demoted: {len(overused)} urls")

    # when self-hosting, download every usable candidate once (verified PNG bytes)
    fetched = {}
    if picon_dir and not args.no_icons:
        want = sorted(
            {
                u
                for _, _, cands in channels_meta
                for u in cands
                if logo_ok.get(u) in ("ok", "unknown")
            }
        )
        if want:
            log(f"downloading {len(want)} logo images for self-hosting ...")
            from concurrent.futures import ThreadPoolExecutor

            with ThreadPoolExecutor(max_workers=16) as ex:
                fetched = dict(zip(want, ex.map(fetch_image_png, want)))
            good = sum(1 for v in fetched.values() if v)
            log(f"self-hosted images: {good} OK, {len(want) - good} unusable")

    channels_out = []
    no_logo = 0
    generated = 0
    rehosted = 0
    for tid, names, cands in channels_meta:
        logo = None
        fname = re.sub(r"[^A-Za-z0-9._-]+", "-", tid) + ".png"
        if picon_dir:
            for u in cands:
                if logo_ok.get(u) not in ("ok", "unknown") or u in overused:
                    continue
                data = fetched.get(u)
                if data:
                    with open(os.path.join(picon_dir, fname), "wb") as f:
                        f.write(data)
                    logo = args.picon_base_url.rstrip("/") + "/" + fname
                    rehosted += 1
                    break
            if not logo:
                path = os.path.join(picon_dir, fname)
                if not os.path.exists(path):
                    make_picon(names[0], path)
                    generated += 1
                logo = args.picon_base_url.rstrip("/") + "/" + fname
        else:
            logo = next(
                (u for u in cands if logo_ok.get(u) == "ok" and u not in overused), None
            ) or next(
                (u for u in cands if logo_ok.get(u) == "unknown" and u not in overused),
                None,
            )
        if not logo:
            no_logo += 1
        channels_out.append((tid, names, logo))
    if generated:
        log(f"generated {generated} name picons in {picon_dir}")
    if rehosted:
        log(f"re-hosted {rehosted} channel logos under {picon_dir}")

    # picons for playlist channels without EPG data too (uniform coverage)
    full_logo_map = {tid: logo for tid, _names, logo in channels_out if logo}
    if args.playlist and picon_dir and not args.no_icons:
        from collections import Counter as _Counter
        from concurrent.futures import ThreadPoolExecutor

        have = set(full_logo_map)
        extra = []
        for t in targets:
            if t["id"] in have:
                continue
            cands = resolve_logo_candidates(
                t, tv_index, m3u_logos, api_logos, iptv_id_by_norm
            )
            extra.append((t["id"], [t["name"]] + t.get("alt_names", []), cands))
        if extra:
            urls = sorted({u for _, _, cands in extra for u in cands})
            if args.no_icon_check:
                ok2 = {u: "ok" for u in urls}
            else:
                log(f"checking {len(urls)} picon URLs for channels without EPG ...")
                with ThreadPoolExecutor(max_workers=16) as ex:
                    ok2 = dict(zip(urls, ex.map(check_icon, urls)))
            firsts = _Counter(
                fp
                for _tid, _n, cands in extra
                if (fp := next((u for u in cands if ok2.get(u) in ("ok", "unknown")), None))
            )
            demoted = {
                u for u, n in firsts.items() if n >= 8 and "tv-logo/tv-logos" not in u
            }
            want = sorted(
                {
                    u
                    for _, _, cands in extra
                    for u in cands
                    if ok2.get(u) in ("ok", "unknown") and u not in demoted
                }
            )
            fetched2 = {}
            if want:
                with ThreadPoolExecutor(max_workers=16) as ex:
                    fetched2 = dict(zip(want, ex.map(fetch_image_png, want)))
            n_real = n_gen = 0
            for tid, names, cands in extra:
                fname = re.sub(r"[^A-Za-z0-9._-]+", "-", tid) + ".png"
                logo = None
                for u in cands:
                    if u in demoted:
                        continue
                    data = fetched2.get(u)
                    if data:
                        with open(os.path.join(picon_dir, fname), "wb") as f:
                            f.write(data)
                        logo = args.picon_base_url.rstrip("/") + "/" + fname
                        n_real += 1
                        break
                if not logo:
                    make_picon(names[0], os.path.join(picon_dir, fname))
                    logo = args.picon_base_url.rstrip("/") + "/" + fname
                    n_gen += 1
                full_logo_map[tid] = logo
            log(
                f"picons for channels without EPG: {n_real} real logos, {n_gen} generated"
            )

    # every channel gets a uniform frosted-glass tile with the logo scaled
    # to fill the frame (readable even at small list sizes)
    if args.playlist and picon_dir:
        g_done = 0
        for t in targets:
            if t["id"] not in full_logo_map:
                continue
            p = os.path.join(
                picon_dir, re.sub(r"[^A-Za-z0-9._-]+", "-", t["id"]) + ".png"
            )
            if os.path.exists(p):
                glassify_picon(p)
                g_done += 1
        if g_done:
            log(f"glass picons applied to {g_done} channels")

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

    if args.fix_playlist:
        if not args.playlist:
            ap.error("--fix-playlist requires --playlist")
        logo_by_tid = full_logo_map
        fixed_path = (
            os.path.splitext(args.out)[0]
            + ("_fixed_trimmed.m3u" if args.trim_playlist else "_fixed.m3u")
        )
        changed = write_fixed_playlist(
            pl_path, fixed_path, logo_by_tid, group_re, trim=args.trim_playlist
        )
        log(
            f"wrote {fixed_path} ({changed} logos replaced) - "
            "keep it private: it contains your stream links"
        )

    with open(
        os.path.join(os.path.dirname(os.path.abspath(args.out)), "logos.json"),
        "w",
        encoding="utf-8",
    ) as f:
        json.dump(full_logo_map, f, indent=1, sort_keys=True)

    report_path = os.path.join(
        os.path.dirname(os.path.abspath(args.out)),
        "playlist_report.txt" if args.playlist else "mapping_report.txt",
    )
    with open(report_path, "w", encoding="utf-8") as f:
        f.write("\n".join(report) + "\n")
        if auto_missing:
            f.write(f"\n{auto_missing} auto-matched iptv-org channels had no source feed/programmes.\n")

    log(
        f"channels written: {len(channels_out)}  |  programmes: {len(programmes_out)}"
        + (f"  |  without logo: {no_logo}" if not args.no_icons else "")
    )
    if missing:
        shown = ", ".join(missing[:30])
        more = f" ... (+{len(missing) - 30} more)" if len(missing) > 30 else ""
        log(f"missing ({len(missing)}): {shown}{more}")


if __name__ == "__main__":
    main()
