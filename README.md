# ChuraBell content

The public content for the ChuraBell app and website (Okinawa), by 21 FLUX.
This repo is the single source of truth: the app and churabell.com read only what
GitHub Pages publishes from here.

Edit (and push to `main`):
- `content.json`: places, restaurants, events, medical info and more.
- `traffic.json`: official travel-status lines (monorail, ferry, airport, roads). See `TRAFFIC.md`.
- `evacuation.json`, `shelters_rain.json`, `shelters_stay.json`: official shelter lists (GSI, Okinawa Prefecture).
  Optional `el` is ground elevation in whole metres from the official GSI elevation API,
  looked up at build time. It is omitted when GSI has no value (`-----`).
- `garbage/`: one official JSON file per Okinawa municipality (41 files). Collection days are
  copied only from official municipal pages, with the source URL and the date last checked.
  Area lists follow official collection splits. If a schedule is unpublished or cannot be
  read reliably, the file is `link_only` (no days are invented).
- `repair.json`: hand-checked repair and renovation shops (plumber, electrician, painter,
  concrete, carpentry, car, motorbike, bicycle). Every phone number is read on the shop's
  own website (or a permitted official source), stored with `phone_source_url` and the
  `checked` date. Nothing is copied from Google Maps or other directories. `name_en` only
  when confirmed (with `name_en_source`); `english_spoken` only as `true` with `english_source`. `dealer_of` and `brands_only` (with a source URL) only when the shop's own site says it is an authorised dealer or repairs only those makes.

Published at https://21flux-japan.github.io/churabell-content/ :
- `content.json` - as is (app + website)
- `places-index.json` - slim list/filter index, generated (website Places page)
- `safety.json` - medical, phone lines, holidays, kids rotation, generated (website Medical & Safety page)
- `traffic.json` - checked and published (website + app)
- `evacuation.json`, `shelters_rain.json`, `shelters_stay.json` - checked and published (website Medical & Safety page)
- `garbage.json` - merged from `garbage/`, checked and published (website Garbage day page)
- `repair.json` - checked and published (website Repairs page)

How publishing works: every push to `main` runs **Validate and publish**
(`.github/workflows/publish.yml`): `validate.py` checks `content.json`, then
`scripts/build_derived.py` builds the files above, and only then is the site deployed -
so a broken file never reaches the app or website. Never commit the generated files.

No user data is stored here.
