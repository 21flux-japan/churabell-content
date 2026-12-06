#!/usr/bin/env python3
"""Build the files GitHub Pages serves, from the files in this repo.

  content.json        copied as is (the app + website read it)
  places-index.json   slim list/filter index for the website's Places page
  safety.json         medical, phone_lines, holidays, kids_rotation (unchanged copy)
                      for the website's Medical & Safety page
  traffic.json        official travel-status lines (website + app), checked here
  evacuation.json     GSI tsunami shelters (website Safety page), checked + copied
  shelters_rain.json  GSI/Okinawa Pref rain & flood shelters (website Safety page), checked + copied
  shelters_stay.json  GSI designated indoor shelters / 指定避難所 (website Safety page), checked + copied
  garbage.json        official municipal garbage collection days (website /garbage), merged from garbage/
  repair.json         hand-checked repair and renovation shops (website /repairs), checked + copied
  (monorail.json and monorail-meta.json are built by scripts/build_monorail.py, a separate step)

Usage: python3 scripts/build_derived.py OUT_DIR
Never edit the generated files; edit content.json / traffic.json and push.
"""
from __future__ import annotations
import json, re, shutil, sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from places_index import build_places_index  # noqa: E402

ROOT = Path(__file__).resolve().parents[1]
SAFETY_KEYS = ("medical", "phone_lines", "holidays", "kids_rotation")


def dump(path: Path, obj) -> None:
  path.write_text(json.dumps(obj, ensure_ascii=False, separators=(",", ":")))


def check_traffic(t) -> None:
  if not isinstance(t, dict) or not isinstance(t.get("items"), list):
    raise SystemExit("traffic.json: needs an object with an \"items\" list")
  for i, it in enumerate(t["items"]):
    if not isinstance(it, dict) or not it.get("id"):
      raise SystemExit(f"traffic.json: items[{i}] needs an \"id\"")



def check_shelter_file(name: str, shelters) -> None:
  if not isinstance(shelters, dict):
    raise SystemExit(f"{name}: needs a JSON object")
  sites = shelters.get("sites")
  if not isinstance(sites, list) or not sites:
    raise SystemExit(f"{name}: needs a non-empty \"sites\" list")
  if "count" in shelters and shelters["count"] != len(sites):
    raise SystemExit(f"{name}: count {shelters['count']} does not match {len(sites)} sites")
  for i, s in enumerate(sites):
    if not isinstance(s, dict):
      raise SystemExit(f"{name}: sites[{i}] needs to be an object")
    for k in ("n", "a", "lat", "lng"):
      if s.get(k) in (None, ""):
        raise SystemExit(f"{name}: sites[{i}] missing {k}")
    try:
      lat, lng = float(s["lat"]), float(s["lng"])
    except (TypeError, ValueError):
      raise SystemExit(f"{name}: sites[{i}] lat/lng must be numbers")
    if not (24.0 <= lat <= 28.0 and 122.0 <= lng <= 132.0):
      raise SystemExit(f"{name}: sites[{i}] coordinates outside Okinawa range")
    if name == "shelters_stay.json" and ("capacity" in s or "cap" in s or "収容人数" in s):
      raise SystemExit(f"{name}: sites[{i}] has a capacity field (official CSV has none)")
    if "el" in s:
      el = s["el"]
      if isinstance(el, bool) or not isinstance(el, int):
        raise SystemExit(f"{name}: sites[{i}] el must be a whole number of metres")
      if el < -50 or el > 3000:
        raise SystemExit(f"{name}: sites[{i}] el {el} m is outside a plausible Okinawa range")



OKINAWA_CODES = (
    "4720100","4720500","4720700","4720800","4720900","4721000","4721100",
    "4721200","4721300","4721400","4721500","4730100","4730200","4730300",
    "4730600","4730800","4731100","4731300","4731400","4731500","4732400",
    "4732500","4732600","4732700","4732800","4732900","4734800","4735000",
    "4735300","4735400","4735500","4735600","4735700","4735800","4735900",
    "4736000","4736100","4736200","4737500","4738100","4738200",
)
COVERAGE = {"full", "partial", "link_only"}


def check_garbage_file(name: str, rec) -> None:
  if not isinstance(rec, dict):
    raise SystemExit(f"{name}: needs a JSON object")
  code = rec.get("code")
  if code not in OKINAWA_CODES:
    raise SystemExit(f"{name}: invalid or missing municipality code")
  if rec.get("coverage") not in COVERAGE:
    raise SystemExit(f"{name}: coverage must be full, partial, or link_only")
  url = rec.get("source_url") or ""
  if not isinstance(url, str) or not url.startswith("http"):
    raise SystemExit(f"{name}: source_url must be an official http(s) URL")
  checked = rec.get("checked") or ""
  if not isinstance(checked, str) or len(checked) < 10:
    raise SystemExit(f"{name}: checked date missing")
  areas = rec.get("areas") or []
  if not isinstance(areas, list):
    raise SystemExit(f"{name}: areas must be a list")
  if rec["coverage"] == "full" and not areas:
    raise SystemExit(f"{name}: full coverage needs at least one official area")
  ids = set()
  for i, a in enumerate(areas):
    if not isinstance(a, dict) or not a.get("id") or not a.get("name_ja"):
      raise SystemExit(f"{name}: areas[{i}] needs id and name_ja")
    if a["id"] in ids:
      raise SystemExit(f"{name}: duplicate area id {a['id']}")
    ids.add(a["id"])
    days = a.get("days_raw") or {}
    sched = a.get("sched") or {}
    if rec["coverage"] == "full":
      if not days or not sched:
        raise SystemExit(f"{name}: areas[{i}] full coverage needs days_raw and sched")
    for cid, rules in sched.items():
      if cid not in days:
        raise SystemExit(f"{name}: areas[{i}] sched key {cid} missing from days_raw")
      if not isinstance(rules, list) or not rules:
        raise SystemExit(f"{name}: areas[{i}] {cid} sched must be a non-empty list")


REPAIR_CATS = ("plumber", "electrician", "painter", "concrete", "carpentry", "car", "motorbike", "bicycle")
REPAIR_HOUSE = {"plumber", "electrician", "painter", "concrete", "carpentry"}
REPAIR_KEYS = {"id", "category", "group", "name_ja", "name_en", "name_en_source", "town", "address_ja",
               "phone", "mobile", "phone_source_url", "checked", "english_spoken", "english_source",
               "lat", "lng", "brands_only", "brands_source_url", "dealer_of", "dealer_source_url"}
REPAIR_BRANDS = (
    "Toyota", "Honda", "Nissan", "Mazda", "Subaru", "Suzuki", "Daihatsu", "Mitsubishi",
    "Yamaha", "Kawasaki", "Triumph",
)
PHONE_RE = re.compile(r"^0\d{1,4}-\d{1,4}-\d{4}$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def check_repair_brands(s, w, key, src_key) -> None:
  """brands_only / dealer_of: only when the shop's own site says so, with a source URL."""
  if key not in s and src_key not in s:
    return
  val, src = s.get(key), s.get(src_key)
  if not isinstance(val, list) or not val or any(not isinstance(b, str) for b in val):
    raise SystemExit(f"{w} {key} must be a non-empty list of brand names")
  if len(set(val)) != len(val):
    raise SystemExit(f"{w} {key} has a repeated brand")
  for b in val:
    if b not in REPAIR_BRANDS:
      raise SystemExit(f"{w} {key} unknown brand {b!r}")
  if not str(src or "").startswith(("https://", "http://")):
    raise SystemExit(f"{w} {key} needs {src_key} on the shop's own site")



def check_repair(rec) -> None:
  """repair.json: every shop needs a phone read on the shop's own site (or a permitted
  official source), with the URL and the date it was checked. English only when confirmed."""
  name = "repair.json"
  if not isinstance(rec, dict) or rec.get("schema") != "churabell-repair-v1":
    raise SystemExit(f"{name}: needs schema churabell-repair-v1")
  shops = rec.get("shops")
  if not isinstance(shops, list) or not shops:
    raise SystemExit(f"{name}: needs a non-empty \"shops\" list")
  if rec.get("count") != len(shops):
    raise SystemExit(f"{name}: count {rec.get('count')} does not match {len(shops)} shops")
  for i, o in enumerate(rec.get("official_lists") or []):
    if not isinstance(o, dict) or o.get("town") not in OKINAWA_CODES or not str(o.get("url", "")).startswith("https://"):
      raise SystemExit(f"{name}: official_lists[{i}] needs a town code and an https url")
  ids, phones = set(), set()
  for i, s in enumerate(shops):
    w = f"{name}: shops[{i}]"
    if not isinstance(s, dict):
      raise SystemExit(f"{w} needs to be an object")
    extra = set(s) - REPAIR_KEYS
    if extra:
      raise SystemExit(f"{w} unknown field(s): {', '.join(sorted(extra))}")
    for k in ("id", "category", "name_ja", "town", "address_ja", "phone", "phone_source_url", "checked"):
      if s.get(k) in (None, ""):
        raise SystemExit(f"{w} missing {k}")
    if not re.fullmatch(r"[a-z0-9][a-z0-9\-]*", s["id"]) or s["id"] in ids:
      raise SystemExit(f"{w} id must be unique lowercase letters, digits and dashes")
    ids.add(s["id"])
    if s["category"] not in REPAIR_CATS:
      raise SystemExit(f"{w} category must be one of {', '.join(REPAIR_CATS)}")
    want_group = "house" if s["category"] in REPAIR_HOUSE else None
    if s.get("group") != want_group:
      raise SystemExit(f"{w} group must be {want_group!r} for {s['category']}")
    if s["town"] not in OKINAWA_CODES:
      raise SystemExit(f"{w} town must be an Okinawa municipality code")
    if not PHONE_RE.match(s["phone"]):
      raise SystemExit(f"{w} phone must look like 098-123-4567")
    if s["phone"] in phones:
      raise SystemExit(f"{w} duplicate phone {s['phone']}")
    phones.add(s["phone"])
    is_mobile = s["phone"].startswith(("090-", "080-", "070-"))
    if bool(s.get("mobile")) != is_mobile:
      raise SystemExit(f"{w} mobile must be true exactly when the phone is a 090/080/070 number")
    if not str(s["phone_source_url"]).startswith(("https://", "http://")):
      raise SystemExit(f"{w} phone_source_url must be the shop's own page")
    if not DATE_RE.match(str(s["checked"])):
      raise SystemExit(f"{w} checked must be YYYY-MM-DD")
    if s.get("name_en") and not s.get("name_en_source"):
      raise SystemExit(f"{w} name_en needs name_en_source")
    if "english_spoken" in s:
      if s["english_spoken"] is not True or not str(s.get("english_source", "")).startswith("http"):
        raise SystemExit(f"{w} english_spoken is only set as true, with an english_source URL")
    elif s.get("english_source"):
      raise SystemExit(f"{w} english_source without english_spoken")
    if ("lat" in s) != ("lng" in s):
      raise SystemExit(f"{w} needs both lat and lng, or neither")
    if "lat" in s and not (24.0 <= float(s["lat"]) <= 28.0 and 122.0 <= float(s["lng"]) <= 132.0):
      raise SystemExit(f"{w} coordinates outside Okinawa range")
    check_repair_brands(s, w, "brands_only", "brands_source_url")
    check_repair_brands(s, w, "dealer_of", "dealer_source_url")


def build_garbage() -> dict:
  folder = ROOT / "garbage"
  if not folder.is_dir():
    raise SystemExit("garbage/: folder missing")
  munis = []
  seen = set()
  for code in OKINAWA_CODES:
    path = folder / f"{code}.json"
    if not path.is_file():
      raise SystemExit(f"garbage/{code}.json missing")
    rec = json.loads(path.read_text())
    check_garbage_file(path.name, rec)
    if rec["code"] != code:
      raise SystemExit(f"{path.name}: code {rec['code']} does not match filename")
    munis.append(rec)
    seen.add(code)
  extra = sorted(p.name for p in folder.glob("*.json") if p.stem not in seen)
  if extra:
    raise SystemExit("garbage/: unexpected files " + ", ".join(extra))
  return {
    "schema": "churabell-garbage-v1",
    "updated": "2026-12-02",
    "municipalities": munis,
    "count": len(munis),
  }


def main() -> int:
  out = Path(sys.argv[1] if len(sys.argv) > 1 else "site")
  out.mkdir(parents=True, exist_ok=True)
  c = json.loads((ROOT / "content.json").read_text())
  shutil.copyfile(ROOT / "content.json", out / "content.json")
  idx = build_places_index(c)
  dump(out / "places-index.json", idx)
  safety = {"version": c.get("version"), "updated": c.get("updated"), "schema": "safety-v1", "source": "content.json"}
  for k in SAFETY_KEYS:
    if k in c:
      safety[k] = c[k]
  dump(out / "safety.json", safety)
  t = json.loads((ROOT / "traffic.json").read_text())
  check_traffic(t)
  dump(out / "traffic.json", t)
  for name in ("evacuation.json", "shelters_rain.json", "shelters_stay.json"):
    shelters = json.loads((ROOT / name).read_text())
    check_shelter_file(name, shelters)
    shutil.copyfile(ROOT / name, out / name)
  g = build_garbage()
  dump(out / "garbage.json", g)
  rp = json.loads((ROOT / "repair.json").read_text())
  check_repair(rp)
  dump(out / "repair.json", rp)
  print(f"built {out}: places={len(idx['places'])} restaurants={len(idx['restaurants'])} "
        f"medical={len(safety.get('medical') or [])} traffic_items={len(t['items'])} "
        f"garbage={g['count']} repair={rp['count']}")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
