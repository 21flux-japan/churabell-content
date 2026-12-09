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
  print(f"built {out}: places={len(idx['places'])} restaurants={len(idx['restaurants'])} "
        f"medical={len(safety.get('medical') or [])} traffic_items={len(t['items'])} "
        f"garbage={g['count']}")
  return 0


if __name__ == "__main__":
  raise SystemExit(main())
