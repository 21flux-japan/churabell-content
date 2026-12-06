#!/usr/bin/env python3
"""Build monorail.json (Yui Rail timetable and fares) from the OTTOP GTFS-JP feed.

Source: OTTOP (Okinawa Transportation Open Data), https://www.ottop.org/gtfs-opendata
Licence: CC BY 4.0 (checked from the OTTOP agency list).
Only the Yui Rail feed (沖縄都市モノレール, agency 4360001000447) is used. Bus times are
not shown on the site; the page links to each bus company's own site instead.

  python3 scripts/build_monorail.py OUT_DIR [--raw DIR] [--prev URL_BASE]

Writes OUT_DIR/monorail.json (timetables for the website /monorail page) and
OUT_DIR/monorail-meta.json (feed content hash, dates, attribution).

Download key: env OTTOP_GTFS_KEY (GitHub secret, the key OTTOP publishes on its
own page). Without it the download links are read from the OTTOP page.
The key is never printed. --raw DIR reads DIR/<agency>.zip instead (local test).
If downloads fail, the last published monorail files are reused (--prev).

What is kept: stops (Japanese name, official kana and English from the feed's
translations only, never machine translated), routes, trips folded into stop
patterns, service calendars (calendar + calendar_dates, so holidays and special
days follow the operator), fares from fare_rules. Shapes are dropped.

Also writes "changed=true|false" to $GITHUB_OUTPUT when set, comparing the
feed content hashes with the published monorail-meta.json.
"""
from __future__ import annotations

import csv
import datetime as dt
import hashlib
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

AGENCIES_URL = "https://api3.ottop.org/agencies"
OTTOP_PAGE = "https://www.ottop.org/gtfs-opendata"
DL_RE = re.compile(r"https://api3\.ottop\.org/download/gtfs/([A-Za-z0-9_\-]+)/([0-9_]+)")
PAGES_BASE = "https://21flux-japan.github.io/churabell-content/"
ONLY = ("4360001000447",)  # Yui Rail
UA = "ChuraBell-monorail-build/1.0 (+https://churabell.com/about)"
JST = dt.timezone(dt.timedelta(hours=9))
FORMAT = 1

# Area per operator (filter on the page). Default: from stop positions.
AREA_OVERRIDE = {
  # main island operators that also serve linked islets stay "main"
  "9340001004024": "islands",  # Marix Line (Naha to Kagoshima via Amami)
  "5340001010554": "islands",  # Marue Ferry (Naha to Kagoshima via Amami)
}
ROUTE_KIND = {0: "tram", 1: "rail", 2: "rail", 3: "bus", 4: "ferry", 1702: "other"}


def log(*a):
  print(*a, file=sys.stderr, flush=True)


def http_get(url: str, timeout: int = 90) -> bytes:
  req = urllib.request.Request(url, headers={"User-Agent": UA})
  with urllib.request.urlopen(req, timeout=timeout) as r:
    return r.read()


def safe(url: str) -> str:
  """URL for logs, with the download key masked."""
  return DL_RE.sub(lambda m: "https://api3.ottop.org/download/gtfs/***/" + m.group(2), url)


# ---------------------------------------------------------------- download

def download_urls(codes: list[str]) -> dict[str, str]:
  key = os.environ.get("OTTOP_GTFS_KEY", "").strip()
  if key:
    if os.environ.get("GITHUB_ACTIONS"):
      print(f"::add-mask::{key}")
    return {c: f"https://api3.ottop.org/download/gtfs/{key}/{c}" for c in codes}
  html = http_get(OTTOP_PAGE).decode("utf-8", "replace")
  found = {}
  for m in DL_RE.finditer(html):
    if os.environ.get("GITHUB_ACTIONS"):
      print(f"::add-mask::{m.group(1)}")
    found[m.group(2)] = m.group(0)
  if not found:
    raise RuntimeError("no download links on the OTTOP page")
  # Same key for every agency.
  some_key = DL_RE.match(next(iter(found.values()))).group(1)
  return {c: found.get(c) or f"https://api3.ottop.org/download/gtfs/{some_key}/{c}" for c in codes}


def fetch_feeds(raw_dir: Path | None) -> tuple[list[dict], dict[str, bytes]]:
  if raw_dir:
    agencies = json.loads((raw_dir.parent / "agencies.json").read_text())["agencies"] \
      if (raw_dir.parent / "agencies.json").is_file() else json.loads(http_get(AGENCIES_URL))["agencies"]
    agencies = [a for a in agencies if a["code"] in ONLY]
    zips = {}
    for a in agencies:
      p = raw_dir / f"{a['code']}.zip"
      if p.is_file():
        zips[a["code"]] = p.read_bytes()
    return agencies, zips
  agencies = [a for a in json.loads(http_get(AGENCIES_URL))["agencies"] if a["code"] in ONLY]
  urls = download_urls([a["code"] for a in agencies])
  zips = {}
  for a in agencies:
    c = a["code"]
    for attempt in range(3):
      try:
        body = http_get(urls[c])
        zipfile.ZipFile(io.BytesIO(body)).testzip()
        zips[c] = body
        break
      except Exception as e:  # noqa: BLE001
        log(f"  {c}: download failed ({type(e).__name__}) {safe(urls[c])}")
        time.sleep(3 + attempt * 5)
    time.sleep(1.2)  # stay well under 60 zips a minute
  return agencies, zips


# ---------------------------------------------------------------- parse

def rd(z: zipfile.ZipFile, name: str) -> list[dict]:
  try:
    with z.open(name) as f:
      return list(csv.DictReader(io.TextIOWrapper(f, encoding="utf-8-sig")))
  except KeyError:
    return []


def content_hash(z: zipfile.ZipFile) -> str:
  """Hash of the feed files (not the zip, whose timestamps change per download)."""
  h = hashlib.sha256()
  for n in sorted(z.namelist()):
    if n.endswith("/") or n.startswith("shapes"):
      continue
    h.update(n.encode()); h.update(b"\0"); h.update(z.read(n)); h.update(b"\0")
  return h.hexdigest()[:20]


def hhmm(s: str) -> int | None:
  s = (s or "").strip()
  if not s:
    return None
  p = s.split(":")
  return int(p[0]) * 60 + int(p[1]) + (1 if len(p) > 2 and int(p[2]) >= 30 else 0)


def translations(z):
  """(table, field, lang) -> {field_value or ('id', record_id): text}."""
  out: dict = {}
  for r in rd(z, "translations.txt"):
    t, f, lang, txt = r.get("table_name", ""), r.get("field_name", ""), r.get("language", ""), (r.get("translation") or "").strip()
    if not (t and f and lang and txt):
      continue
    d = out.setdefault((t, f, lang), {})
    if r.get("record_id"):
      d[("id", r["record_id"])] = txt
    if r.get("field_value"):
      d[r["field_value"]] = txt
  return out


def tr(T, table, field, lang, value, rid=None):
  d = T.get((table, field, lang))
  if not d:
    return ""
  v = d.get(("id", rid)) if rid else None
  v = v or d.get(value) or ""
  return "" if v == value else v


def clean_en(s: str, ja: str) -> str:
  s = (s or "").strip()
  if not s or s == ja or not re.search(r"[A-Za-z]", s) or re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", s):
    return ""
  return s


def clean_kana(s: str, ja: str) -> str:
  s = (s or "").strip()
  if not s or s == ja or not re.fullmatch(r"[\u3040-\u30ff\u30fc\u3000\s・（）()0-9０-９\-－ー]+", s):
    return ""
  return s


B64 = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_"


def area_of(stops_ll: list[tuple[float, float]]) -> str:
  if not stops_ll:
    return "main"
  lat = sorted(x[0] for x in stops_ll)[len(stops_ll) // 2]
  lon = sorted(x[1] for x in stops_ll)[len(stops_ll) // 2]
  if lon < 124.45 and lat < 25.0:
    return "yaeyama"
  if lon < 125.7 and lat < 25.2:
    return "miyako"
  if lat > 27.2:
    return "islands"
  # main island body (rough box minus offshore islands handled by the islands list)
  if 127.62 <= lon <= 128.36 and 26.07 <= lat <= 26.95:
    return "main"
  return "islands"


ISLAND_AGENCIES = {  # operators serving islands off the main island (stops partly at main island ports)
  "5000020473600", "9000020473596", "4360001000835", "6360002013009", "8360003004772",
  "2360003002575", "2000020473545", "4000020473618", "2000020473537", "7360001012407",
  "5000020473154", "2000020473553", "1360003002626", "5290801024676",
}


def build(agencies: list[dict], zips: dict[str, bytes], today: dt.date) -> tuple[dict, dict]:
  today_i = int(today.strftime("%Y%m%d"))
  A, ST, RT, SV, HS, PT = [], [], [], [], [], []
  hs_idx: dict = {}
  meta_feeds = []
  for a in agencies:
    code = a["code"]
    lic = (a.get("license") or "").replace(" ", "").upper()
    if lic not in ("CC-BY4.0", "CCBY4.0"):
      log(f"  {code}: skipped, licence {a.get('license')!r}")
      continue
    if code not in zips:
      log(f"  {code}: no feed")
      continue
    z = zipfile.ZipFile(io.BytesIO(zips[code]))
    T = translations(z)
    fi = (rd(z, "feed_info.txt") or [{}])[0]
    agency = (rd(z, "agency.txt") or [{}])[0]
    ag_ja = (agency.get("agency_name") or a.get("name") or "").strip()
    cal, cd = rd(z, "calendar.txt"), rd(z, "calendar_dates.txt")
    # Feed end = last date any service runs.
    ends = [int(r["end_date"]) for r in cal if r.get("end_date")] + [int(r["date"]) for r in cd if r.get("exception_type") == "1"]
    fend = max(ends) if ends else int(fi.get("feed_end_date") or 0)
    fstart = int(fi.get("feed_start_date") or 0) or min([int(r["start_date"]) for r in cal] or [0])
    chash = content_hash(z)
    stops_raw = rd(z, "stops.txt")
    area = AREA_OVERRIDE.get(code) or ("islands" if code in ISLAND_AGENCIES else area_of(
      [(float(s["stop_lat"]), float(s["stop_lon"])) for s in stops_raw if s.get("stop_lat")]))
    kinds = sorted({ROUTE_KIND.get(int(r.get("route_type") or 3), "other") for r in rd(z, "routes.txt")})
    entry = {
      "id": code, "ja": ag_ja, "en": clean_en(tr(T, "agency", "agency_name", "en", agency.get("agency_name", ""), agency.get("agency_id")), ag_ja),
      "url": (agency.get("agency_url") or "").strip(), "area": area, "kinds": kinds,
      "start": fstart, "end": fend, "ver": (fi.get("feed_version") or "").strip()[:60],
    }
    meta_feeds.append({**entry, "hash": chash, "publisher": (fi.get("feed_publisher_name") or ag_ja).strip(), "licence": a.get("license")})
    if fend and fend < today_i:
      entry["expired"] = True
      A.append(entry)
      log(f"  {code} {ag_ja}: timetable ended {fend}, listed but not routed")
      continue
    ai = len(A)
    A.append(entry)

    # stops
    sidx = {}
    for s in stops_raw:
      if (s.get("location_type") or "0") not in ("0", ""):
        continue
      ja = (s.get("stop_name") or "").strip()
      try:
        lat, lon = float(s["stop_lat"]), float(s["stop_lon"])
      except (KeyError, ValueError):
        continue
      en = clean_en(tr(T, "stops", "stop_name", "en", ja, s.get("stop_id")), ja)
      kana = clean_kana(tr(T, "stops", "stop_name", "ja-Hrkt", ja, s.get("stop_id")), ja)
      sidx[s["stop_id"]] = len(ST)
      ST.append([ja, kana or 0, en or 0, round(lat * 1e5), round(lon * 1e5), ai, s.get("zone_id") or ""])

    # routes
    ridx = {}
    for r in rd(z, "routes.txt"):
      short = (r.get("route_short_name") or "").strip()
      long_ = (r.get("route_long_name") or "").strip()
      en = clean_en(tr(T, "routes", "route_long_name", "en", long_, r.get("route_id")), long_) if long_ else ""
      ridx[r["route_id"]] = len(RT)
      RT.append([ai, short, long_, en or 0, ROUTE_KIND.get(int(r.get("route_type") or 3), "other"),
                 (r.get("route_color") or "").strip().upper()[:6] or 0, r["route_id"]])

    # services
    svidx = {}
    adds: dict = {}
    rems: dict = {}
    for r in cd:
      (adds if r.get("exception_type") == "1" else rems).setdefault(r["service_id"], []).append(int(r["date"]))
    days = ("monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday")
    sids = {r["service_id"] for r in cal} | set(adds) | set(rems)
    calmap = {r["service_id"]: r for r in cal}
    for sid in sorted(sids):
      c = calmap.get(sid)
      mask = sum((1 << i) for i, d in enumerate(days) if c and c.get(d) == "1")
      start = int(c["start_date"]) if c else 0
      end = int(c["end_date"]) if c else 0
      ad = sorted(d for d in adds.get(sid, []) if d >= today_i)
      rm = sorted(d for d in rems.get(sid, []) if d >= today_i)
      if (end < today_i or not mask) and not ad:
        continue
      if end < today_i:
        mask, start, end = 0, 0, 0
      svidx[sid] = len(SV)
      SV.append([mask, start, end, ad, rm])

    # fares
    fa = {r["fare_id"]: int(float(r["price"])) for r in rd(z, "fare_attributes.txt") if r.get("price")}
    rules: dict = {}
    for r in rd(z, "fare_rules.txt"):
      if r.get("fare_id") in fa:
        rules.setdefault((r.get("route_id") or "", r.get("origin_id") or "", r.get("destination_id") or ""), fa[r["fare_id"]])
    prices = sorted(set(rules.values()))
    pidx = {p: i for i, p in enumerate(prices)}
    width = 1 if len(prices) < 64 else 2
    entry["fares"] = prices
    entry["fw"] = width

    def enc(i):
      if width == 1:
        return B64[i]
      return B64[i // 64] + B64[i % 64]

    def fare(route_id, zo, zd):
      for k in ((route_id, zo, zd), ("", zo, zd), (route_id, "", ""), (route_id, zo, ""), (route_id, "", zd)):
        if k in rules:
          return rules[k]
      return None

    # trips -> patterns
    trips = {t["trip_id"]: t for t in rd(z, "trips.txt")}
    seqs: dict = {}
    for r in rd(z, "stop_times.txt"):
      seqs.setdefault(r["trip_id"], []).append(r)
    trip_heads = {}
    pat: dict = {}
    for tid, rows in seqs.items():
      t = trips.get(tid)
      if not t or t.get("service_id") not in svidx or t.get("route_id") not in ridx:
        continue
      rows.sort(key=lambda r: int(r["stop_sequence"]))
      rows = [r for r in rows if r["stop_id"] in sidx]
      if len(rows) < 2:
        continue
      arr = [hhmm(r.get("arrival_time")) for r in rows]
      dep = [hhmm(r.get("departure_time")) for r in rows]
      # Fill untimed stops by linear interpolation between timed ones.
      tm = [d if d is not None else a_ for a_, d in zip(arr, dep)]
      known = [i for i, v in enumerate(tm) if v is not None]
      if len(known) < 2 or known[0] != 0 or known[-1] != len(tm) - 1:
        continue
      for k in range(len(known) - 1):
        i0, i1 = known[k], known[k + 1]
        for i in range(i0 + 1, i1):
          tm[i] = round(tm[i0] + (tm[i1] - tm[i0]) * (i - i0) / (i1 - i0))
      arr = [a_ if a_ is not None else tm[i] for i, a_ in enumerate(arr)]
      dep = [d if d is not None else tm[i] for i, d in enumerate(dep)]
      head_ja = (t.get("trip_headsign") or "").strip() or (rows[-1].get("stop_headsign") or "").strip()
      head_en = clean_en(tr(T, "trips", "trip_headsign", "en", head_ja, tid), head_ja) if head_ja else ""
      hk = (head_ja, head_en)
      if hk not in hs_idx:
        hs_idx[hk] = len(HS)
        HS.append([head_ja, head_en or 0])
      nb = tuple(i for i, r in enumerate(rows) if (r.get("pickup_type") or "0") == "1")
      na = tuple(i for i, r in enumerate(rows) if (r.get("drop_off_type") or "0") == "1")
      key = (ridx[t["route_id"]], hs_idx[hk], tuple(sidx[r["stop_id"]] for r in rows), nb, na)
      start = dep[0]
      prof = tuple(d - start for d in dep)
      dwell = tuple(d - a_ for a_, d in zip(arr, dep))
      if any(dwell):
        prof = prof + dwell
      p = pat.setdefault(key, {"profiles": {}, "trips": [], "route_id": t["route_id"]})
      pi = p["profiles"].setdefault(prof, len(p["profiles"]))
      p["trips"].append((start, svidx[t["service_id"]], pi))
    for (ri, hi, stops, nb, na), p in pat.items():
      p["trips"].sort()
      o = {"r": ri, "h": hi, "s": list(stops), "p": [list(x) for x in p["profiles"]],
           "t": [v for tr_ in p["trips"] for v in (tr_[0], tr_[1], tr_[2])]}
      if nb:
        o["nb"] = list(nb)
      if na:
        o["na"] = list(na)
      if rules:
        chars, any_fare = [], False
        n = len(stops)
        for i in range(n - 1):
          zo = ST[stops[i]][6]
          for j in range(i + 1, n):
            f = fare(p["route_id"], zo, ST[stops[j]][6])
            if f is None:
              chars.append("." * width)
            else:
              any_fare = True
              chars.append(enc(pidx[f]))
        if any_fare:
          o["f"] = "".join(chars)
      PT.append(o)
    log(f"  {code} {ag_ja}: {len(sidx)} stops, {len(ridx)} routes, {sum(len(p['trips']) for p in pat.values())} trips, {len(pat)} patterns, {len(prices)} fares, end {fend}")

  # Drop zone ids from the output (only used for fares), drop unused stops.
  used = sorted({s for p in PT for s in p["s"]})
  remap = {old: new for new, old in enumerate(used)}
  stops_out = [ST[i][:6] for i in used]
  for p in PT:
    p["s"] = [remap[s] for s in p["s"]]
  for r in RT:
    r.pop()  # route_id
  built = dt.datetime.now(JST).replace(microsecond=0).isoformat()
  attribution = {
    "ja": "このサイトは以下の著作物を改変して利用しています。沖縄都市モノレール（ゆいレール）GTFS-JPデータ、OTTOP・沖縄都市モノレール株式会社、クリエイティブ・コモンズ・ライセンス表示4.0国際 (https://creativecommons.org/licenses/by/4.0/deed.ja)",
    "en": "This site uses the following works in modified form: Okinawa Urban Monorail (Yui Rail) GTFS-JP data, OTTOP and Okinawa Urban Monorail, Inc., Creative Commons Attribution 4.0 International (https://creativecommons.org/licenses/by/4.0/)",
    "source": OTTOP_PAGE,
  }
  data = {"v": FORMAT, "built": built, "attr": attribution, "ag": A, "st": stops_out, "rt": RT,
          "sv": SV, "hs": HS, "pt": PT}
  meta = {"v": FORMAT, "built": built, "attr": attribution,
          "feeds": sorted(meta_feeds, key=lambda f: f["id"]),
          "hash": hashlib.sha256("".join(f["id"] + f["hash"] for f in sorted(meta_feeds, key=lambda f: f["id"])).encode()).hexdigest()[:20]}
  return data, meta


# ---------------------------------------------------------------- checks

def add_line(data: dict) -> None:
  """Station order along the line and a full station-to-station fare matrix (yen)."""
  pt, st = data["pt"], data["st"]
  longest = max(pt, key=lambda p: len(p["s"]))
  line = list(longest["s"])
  if st[line[0]][0] != "那覇空港駅":
    line.reverse()
  ag = data["ag"][0]
  B = "0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz-_"
  n = len(line)
  fm = [[0] * n for _ in range(n)]
  for p in pt:
    if "f" not in p:
      continue
    s_, m = p["s"], len(p["s"])
    for i in range(m - 1):
      for j in range(i + 1, m):
        c = p["f"][(i * (2 * m - i - 1)) // 2 + (j - i - 1)]
        if c == ".":
          continue
        a, b = line.index(s_[i]), line.index(s_[j])
        fm[a][b] = fm[a][b] or ag["fares"][B.index(c)]
  for a in range(n):
    for b in range(n):
      if a != b and not fm[a][b] and fm[b][a]:
        fm[a][b] = fm[b][a]
  data["line"] = line
  data["fm"] = fm


def check(data: dict, meta: dict) -> None:
  def fail(msg):
    raise SystemExit("monorail.json: " + msg)
  ag, st, rt, sv, hs, pt = (data[k] for k in ("ag", "st", "rt", "sv", "hs", "pt"))
  if len(ag) != 1 or ag[0]["id"] != ONLY[0] or ag[0].get("expired"):
    fail("Yui Rail feed missing or ended")
  if len(st) != 19 or sum(1 for s in st if s[2]) != 19:
    fail(f"expected 19 stations with official English names, got {len(st)}")
  for i, s in enumerate(st):
    if not (2_610_000 <= s[3] <= 2_630_000 and 12_760_000 <= s[4] <= 12_780_000):
      fail(f"station {i} {s[0]} outside Naha / Urasoe")
    if re.search(r"[\u3040-\u30ff\u4e00-\u9fff]", s[2]):
      fail(f"station {i} English name has Japanese text")
  if not pt or sum(len(p["t"]) // 3 for p in pt) < 500:
    fail("too few trains")
  for i, p in enumerate(pt):
    n = len(p["s"])
    if any(not (0 <= s < len(st)) for s in p["s"]):
      fail(f"pattern {i} bad station index")
    for prof in p["p"]:
      if len(prof) not in (n, 2 * n):
        fail(f"pattern {i} profile length")
      deps = prof[:n]
      if deps[0] != 0 or any(b < a for a, b in zip(deps, deps[1:])):
        fail(f"pattern {i} times go backwards")
    t = p["t"]
    for k in range(0, len(t), 3):
      if not (0 <= t[k] < 48 * 60) or not (0 <= t[k + 1] < len(sv)) or not (0 <= t[k + 2] < len(p["p"])):
        fail(f"pattern {i} trip {k // 3}")
  line, fm = data.get("line"), data.get("fm")
  if not line or len(line) != 19 or sorted(line) != list(range(19)):
    fail("station order")
  for a in range(19):
    for b in range(19):
      if a != b and not (150 <= fm[a][b] <= 600):
        fail(f"fare {st[line[a]][0]} to {st[line[b]][0]} missing or odd: {fm[a][b]}")


def main() -> int:
  args = sys.argv[1:]
  if not args:
    print(__doc__)
    return 2
  out = Path(args[0])
  raw = Path(args[args.index("--raw") + 1]) if "--raw" in args else None
  prev = args[args.index("--prev") + 1] if "--prev" in args else PAGES_BASE
  out.mkdir(parents=True, exist_ok=True)
  today = dt.datetime.now(JST).date()
  prev_meta = None
  try:
    prev_meta = json.loads(http_get(prev + "monorail-meta.json", 30))
  except Exception:  # noqa: BLE001
    log("no published monorail-meta.json yet")
  try:
    agencies, zips = fetch_feeds(raw)
    if ONLY[0] not in zips:
      raise RuntimeError("Yui Rail feed not downloaded")
    data, meta = build(agencies, zips, today)
    add_line(data)
    check(data, meta)
  except Exception as e:  # noqa: BLE001
    log(f"monorail build failed ({type(e).__name__}: {str(e)[:200]}); reusing the published files")
    try:
      body = http_get(prev + "monorail.json", 60)
      mbody = http_get(prev + "monorail-meta.json", 30)
      check(json.loads(body), json.loads(mbody))
    except SystemExit:
      raise
    except Exception:
      raise SystemExit("monorail: build failed and no published copy to fall back to")
    (out / "monorail.json").write_bytes(body)
    (out / "monorail-meta.json").write_bytes(mbody)
    _output("changed", "false")
    return 0
  (out / "monorail.json").write_text(json.dumps(data, ensure_ascii=False, separators=(",", ":")))
  (out / "monorail-meta.json").write_text(json.dumps(meta, ensure_ascii=False, separators=(",", ":"), indent=None))
  changed = not prev_meta or prev_meta.get("hash") != meta["hash"] or prev_meta.get("v") != meta["v"]
  _output("changed", "true" if changed else "false")
  size = (out / "monorail.json").stat().st_size
  log(f"monorail.json: {size:,} bytes, {len(data['st'])} stops, {len(data['pt'])} patterns, "
      f"{sum(len(p['t']) // 3 for p in data['pt'])} trips, {sum(1 for a in data['ag'] if not a.get('expired'))} operators; changed={changed}")
  return 0


def _output(k: str, v: str) -> None:
  p = os.environ.get("GITHUB_OUTPUT")
  if p:
    with open(p, "a") as f:
      f.write(f"{k}={v}\n")


if __name__ == "__main__":
  sys.exit(main())
