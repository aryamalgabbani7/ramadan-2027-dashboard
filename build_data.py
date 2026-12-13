"""Ramadan 2027 launches dashboard: CT API + target sheet -> site/data.json (aggregates only).

CT API key: env CT_API_KEY (GitHub secret), else AYA Analytics Agent/.env on the Mac.
Targets: read from the Google Sheet on every run, by a service account
(env GOOGLE_SERVICE_ACCOUNT_JSON) or, without one, the sheet's view-with-link CSV.
If the sheet can't be read, the last good copy in plan.json is used and the page says so.
Caches each SKU's step dates in .ct_cache.json (no titles/images).
Run:  python3 build_data.py
"""
import csv, io, json, math, os, sys, time, urllib.request, urllib.error, urllib.parse
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
ENV = os.path.expanduser("~/Desktop/Claude Code/AYA Analytics Agent/.env")
CACHE = os.path.join(HERE, ".ct_cache.json")
OUT = os.path.join(HERE, "site", "data.json")
PLAN = os.path.join(HERE, "plan.json")
SHEET_ID = "17GsXytHwtSsCKKxIV2VRpyQGtZlqrhQx9aMHJfgswyM"
COLL = {"r2027": "58a9e648-53d4-48d3-9cb3-8abf2cdfa7ba",   # "Ramdan 2027"
        "r2026": "bf234563-b795-452d-828b-e7989b1c225a"}   # "Ramadan 2026" (last year)
SRC = ("aya", "supplier")

plan = json.load(open(PLAN))

# ---------- targets from the Google Sheet ----------
def sheet_values(rng):
    sa = os.environ.get("GOOGLE_SERVICE_ACCOUNT_JSON")
    if sa:
        from google.oauth2 import service_account
        from google.auth.transport.requests import AuthorizedSession
        creds = service_account.Credentials.from_service_account_info(
            json.loads(sa), scopes=["https://www.googleapis.com/auth/spreadsheets.readonly"])
        r = AuthorizedSession(creds).get(
            f"https://sheets.googleapis.com/v4/spreadsheets/{SHEET_ID}/values/{urllib.parse.quote(rng)}",
            params={"valueRenderOption": "UNFORMATTED_VALUE"}, timeout=60)
        r.raise_for_status()
        return r.json().get("values", [])
    tab, cells = rng.split("!")
    url = (f"https://docs.google.com/spreadsheets/d/{SHEET_ID}/gviz/tq?tqx=out:csv&headers=0"
           f"&sheet={urllib.parse.quote(tab)}&range={cells}")
    with urllib.request.urlopen(url, timeout=60) as f:
        return list(csv.reader(io.StringIO(f.read().decode("utf-8"))))

def num(v):
    try: return float(v) if str(v).strip() != "" else 0.0
    except ValueError: return 0.0

def read_sheet_plan():
    rows = []
    for r in sheet_values("Designers!A5:M29"):
        r = list(r) + [""] * (13 - len(r))
        if not str(r[0]).strip(): continue
        src = {"By AYA": "aya", "By Supplier": "supplier"}[str(r[1]).strip()]
        rows.append({"designer": str(r[0]).strip(), "source": src, "wave": str(r[2]).strip(),
                     "weeks": [num(v) for v in r[3:13]]})
    lead = [num(r[0]) for r in sheet_values("Settings!B6:B7")]
    waves = [num(r[0]) for r in sheet_values("Settings!B10:B11")]
    steps = sheet_values("Settings!B25:C28")
    if len(rows) < 5 or len(lead) != 2 or len(steps) != 4 or not all(lead):
        raise ValueError("sheet layout not as expected")
    return rows, lead, waves, steps

sheet_ok, sheet_err = True, ""
try:
    rows, lead, waves, steps = read_sheet_plan()
    plan["rows"] = rows
    plan["lead_days"] = {"aya": int(lead[0]), "supplier": int(lead[1])}
    plan["step_days"] = {"aya": [num(r[0]) for r in steps], "supplier": [num(r[1]) for r in steps]}
    plan["targets"]["wave1"], plan["targets"]["wave2"] = int(waves[0]), int(waves[1])
    plan["targets"]["buffer"] = int(round(sum(sum(r["weeks"]) for r in rows if r["wave"] == "Buffer")))
    plan["source"] = "Google Sheet 'Ramadan 2027 launches: weekly design targets', read live"
    plan["sheet_read_at"] = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    json.dump(plan, open(PLAN, "w"), ensure_ascii=False, indent=1)   # last good copy
except Exception as e:
    sheet_ok, sheet_err = False, f"{type(e).__name__}: {str(e)[:120]}"
    print("WARNING: target sheet not read, using saved plan.json:", sheet_err, file=sys.stderr)

# ---------- CT API ----------
env = dict(os.environ)
if "CT_API_KEY" not in env and os.path.exists(ENV):
    for line in open(ENV):
        line = line.strip()
        if "=" in line and not line.startswith("#"):
            k, v = line.split("=", 1)
            env.setdefault(k, v.strip().strip('"').strip("'"))
BASE = env.get("CT_BASE_URL") or "https://ponqixszcvyoooybobss.supabase.co/functions/v1/api/v1"
KEY = env["CT_API_KEY"]
calls = 0

def get(path):
    global calls
    for attempt in range(6):
        calls += 1
        req = urllib.request.Request(BASE + path, headers={"X-Api-Key": KEY})
        try:
            with urllib.request.urlopen(req, timeout=60) as f:
                return json.load(f)
        except urllib.error.HTTPError as e:
            if e.code == 429:
                time.sleep(61); continue
            if e.code >= 500:
                time.sleep(20 * (attempt + 1)); continue
            raise SystemExit(f"CT API {e.code} on {path}: {e.read().decode()[:200]}")
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            # network hiccup on the runner (e.g. DNS lookup failed): wait and retry
            print(f"CT network error ({e}); retry {attempt + 1}/5", flush=True)
            time.sleep(20 * (attempt + 1))
    raise SystemExit("CT API unreachable after retries")

def list_collection(cid):
    out, cur = [], None
    while True:
        p = f"/skus?collection={cid}&include=canceled,published&limit=200" + (f"&cursor={cur}" if cur else "")
        d = get(p)
        out += d["data"]
        cur = d.get("nextCursor")
        if not cur:
            return out

def day(m):
    return (m or {}).get("day") if isinstance(m, dict) else m

def slim(card):
    s, fb, pub = card.get("sample") or {}, card.get("firstBuy") or {}, card.get("publishing") or {}
    return {
        "updatedAt": day(card.get("updatedAt")) and card["updatedAt"]["at"],
        "owner": ((card.get("owner") or {}).get("name") or "").strip(),
        "owner_id": (card.get("owner") or {}).get("id"),
        "source": card.get("productionSource"),
        "created": day(card.get("createdAt")),
        "approved": day(s.get("approvedAt")),
        "fb_requested": day(fb.get("requestedAt")),
        "fb_ordered": fb.get("poDate"),
        "fb_received": fb.get("receivedAt"),
        "skipped": bool(fb.get("skipped")),
        "live": day(pub.get("shopifyLiveAt")) or day(pub.get("publishedAt")),
        "canceled": bool(card.get("canceled")),
        "canceled_day": day((card.get("cancellation") or {}).get("at")),
    }

cache = json.load(open(CACHE)) if os.path.exists(CACHE) else {}
r2027 = list_collection(COLL["r2027"])
r2026 = list_collection(COLL["r2026"])
fresh = {}
for row in r2027:
    sku, upd = row["sku"], row["updatedAt"]["at"]
    if sku in cache and cache[sku].get("updatedAt") == upd and "owner_id" in cache[sku]:
        fresh[sku] = cache[sku]; continue
    time.sleep(0.55)                      # stay under 120 calls/min
    rec = slim(get(f"/skus/{sku}"))
    rec["updatedAt"] = upd
    fresh[sku] = rec
json.dump(fresh, open(CACHE, "w"))
designs = list(fresh.values())

# ---------- calendar ----------
riyadh = ZoneInfo("Asia/Riyadh")
today = datetime.now(riyadh).date()
D0 = date.fromisoformat(plan["week1_start"])
DN = date.fromisoformat(plan["range_end"])
days = [D0 + timedelta(i) for i in range((DN - D0).days + 1)]
idx = {d: i for i, d in enumerate(days)}
N = len(days)
P = lambda s: date.fromisoformat(s) if s else None
zeros = lambda: {s: [0.0] * N for s in SRC}

def bucket(arr, src, d, v=1.0, extra=None):
    """Add v at day d; before range -> first day; after range -> extra dict."""
    if d < D0: d = D0
    if d > DN:
        if extra is not None: extra[src] = extra.get(src, 0) + v
        return
    arr[src][idx[d]] += v

# ---------- plan per day ----------
LT = plan["lead_days"]
plan_create, plan_create_launchable, plan_launch = zeros(), zeros(), zeros()
designer_plan = {}            # designer -> src -> per-day list (all rows incl. buffer)
for r in plan["rows"]:
    s = r["source"]
    dp = designer_plan.setdefault(r["designer"], zeros())
    for w, n in enumerate(r["weeks"]):
        if not n: continue
        ws = D0 + timedelta(7 * w)
        wd = [ws + timedelta(k) for k in range(5) if ws + timedelta(k) <= DN]   # Sun-Thu
        for d in wd:
            v = n / len(wd)
            plan_create[s][idx[d]] += v
            dp[s][idx[d]] += v
            if r["wave"] != "Buffer":
                plan_create_launchable[s][idx[d]] += v
                bucket(plan_launch, s, d + timedelta(LT[s]), v)

# ---------- actuals ----------
created, launched, canceled = zeros(), zeros(), zeros()
before_range = 0
unknown_src = 0
def src_of(x):
    global unknown_src
    if x["source"] in SRC: return x["source"]
    unknown_src += 1
    return "aya"
for x in designs:
    s = src_of(x)
    c = P(x["created"])
    if c and c < D0: before_range += 1
    if c: bucket(created, s, c)
    if x["live"]: bucket(launched, s, P(x["live"]))
    if x["canceled"] and x["canceled_day"]: bucket(canceled, s, P(x["canceled_day"]))

# ---------- forecast: designs already in CT ----------
SD = plan["step_days"]
fc_existing, fc_after = zeros(), {}
for x in designs:
    if x["canceled"] or x["live"]: continue
    s = src_of(x)
    t0 = today.toordinal()
    if x["skipped"]:
        a = P(x["approved"])
        base = a.toordinal() if a else max(t0, P(x["created"]).toordinal() + SD[s][0])
        t = max(t0, base + plan["no_fb_days_after_approval"])
    else:
        ds = [P(x[k]) for k in ("created", "approved", "fb_requested", "fb_ordered", "fb_received")]
        k = max(i for i, d in enumerate(ds) if d)          # last finished step
        t = ds[k].toordinal()
        if k == 4:
            t = max(t0, t)
        for j in range(k + 1, 5):
            t = max(t0, t + SD[s][j - 1]) if j == k + 1 else t + SD[s][j - 1]
    bucket(fc_existing, s, date.fromordinal(math.ceil(t)), 1.0, fc_after)

# ---------- forecast: designs not created yet (plan, minus what is already ahead) ----------
fc_new = zeros()
ti = idx.get(today, -1 if today < D0 else N - 1)
for s in SRC:
    due = sum(plan_create_launchable[s][: ti + 1])
    have = sum(1 for x in designs if src_of(x) == s and not x["canceled"])
    backlog = max(0.0, due - have)
    surplus = max(0.0, have - due)
    if backlog:
        bucket(fc_new, s, today + timedelta(LT[s]), backlog, fc_after)
    for i in range(ti + 1, N):
        v = plan_create_launchable[s][i]
        take = min(v, surplus); surplus -= take; v -= take
        if v: bucket(fc_new, s, days[i] + timedelta(LT[s]), v, fc_after)

# ---------- per designer ----------
names = {k.strip(): v for k, v in plan["names"].items()}
per = {}
for x in designs:
    nm = plan.get("owner_ids", {}).get(x.get("owner_id")) or names.get(x["owner"], "Other")
    s = src_of(x)
    p = per.setdefault(nm, {q: {"created": 0, "canceled": 0, "launched": 0} for q in SRC})
    p[s]["created"] += 1
    p[s]["canceled"] += x["canceled"]
    p[s]["launched"] += bool(x["live"])
designers = []
for nm in list(designer_plan) + [n for n in per if n not in designer_plan]:
    dp = designer_plan.get(nm, zeros())
    a = per.get(nm, {q: {"created": 0, "canceled": 0, "launched": 0} for q in SRC})
    designers.append({"name": nm, **{s: {**a[s],
        "due": round(sum(dp[s][: ti + 1]), 1), "target": round(sum(dp[s]))} for s in SRC}})

# ---------- step stats ----------
STEP_KEYS = [("created", "approved"), ("approved", "fb_requested"),
             ("fb_requested", "fb_ordered"), ("fb_ordered", "fb_received")]
steps = []
for s in SRC:
    for j, (a, b) in enumerate(STEP_KEYS):
        fin, wait = [], []
        for x in designs:
            if src_of(x) != s or (j > 0 and x["skipped"]): continue
            da, db_ = P(x[a]), P(x[b])
            if not da: continue
            if db_: fin.append((db_ - da).days)
            elif not x["canceled"] and not x["live"]: wait.append((today - da).days)
        pl = SD[s][j]
        n = len(fin) + len(wait)
        steps.append({"source": s, "step": j + 1, "planned": pl,
            "finished_n": len(fin), "finished_avg": round(sum(fin) / len(fin), 1) if fin else None,
            "waiting_n": len(wait), "waiting_avg": round(sum(wait) / len(wait), 1) if wait else None,
            "longest_wait": max(wait) if wait else None,
            "over_pct": round(100 * sum(1 for v in fin + wait if v > pl) / n) if n else None})

misfiled = sum(1 for r in r2026 if r["createdAt"]["day"] >= plan["week1_start"]
               and r["sku"] not in fresh)
# every design created since week 1 that sits in neither Ramadan collection
recent, cur = [], None
while True:
    d = get(f"/skus?updatedSince={plan['week1_start']}T00:00:00Z&include=canceled,published&limit=200"
            + (f"&cursor={cur}" if cur else ""))
    recent += d["data"]; cur = d.get("nextCursor")
    if not cur: break
ram_ids = set(COLL.values())
untagged = sum(1 for r in recent if r["createdAt"]["day"] >= plan["week1_start"]
               and not any(c["id"] in ram_ids for c in r.get("collections") or []))

r1 = lambda arr: {s: [round(v, 2) for v in arr[s]] for s in SRC}
data = {
    "asOf": datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
    "today": today.isoformat(),
    "days": [d.isoformat() for d in days],
    "plan": {"create": r1(plan_create), "launch": r1(plan_launch),
             "targets": plan["targets"], "lead_days": LT, "step_days": SD,
             "key_dates": plan["key_dates"], "source": plan["source"],
             "sheet_ok": sheet_ok, "sheet_read_at": plan.get("sheet_read_at")},
    "actual": {"created": r1(created), "launched": r1(launched), "canceled": r1(canceled)},
    "forecast": {"existing": r1(fc_existing), "new": r1(fc_new),
                 "after_range": {s: round(fc_after.get(s, 0), 1) for s in SRC}},
    "designers": designers, "steps": steps,
    "counts": {"designs": len(designs), "created_before_6dec": before_range,
               "no_source": unknown_src, "possible_misfiled": misfiled, "no_ramadan_collection": untagged},
}
os.makedirs(os.path.dirname(OUT), exist_ok=True)
json.dump(data, open(OUT, "w"), ensure_ascii=False, separators=(",", ":"))
tot = lambda a: round(sum(sum(a[s]) for s in SRC), 1)
print(f"designs={len(designs)} api_calls={calls} today={today} created={tot(created)} "
      f"launched={tot(launched)} canceled={tot(canceled)} misfiled={misfiled} "
      f"plan_create={tot(plan_create)} plan_launch={tot(plan_launch)} "
      f"fc_existing={tot(fc_existing)} fc_new={tot(fc_new)} after={data['forecast']['after_range']}")
