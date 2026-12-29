#!/usr/bin/env python3
"""
Uppdaterar kursstatistik for AVA-underliggande (guld, olja, koppar, silver, OMXS30, Nvidia).

- Hamtar 5-minutersdata (60 dagar, inklusive for- och efterhandel) och dagsdata fran Yahoo Finance.
- Lagger till nya staplar i en sparad historik (data/history/*.json.gz) som darfor vaxer
  bortom Yahos 60-dagarsfonster.
- Raknar statistik och skriver docs/data/stats.json som webbsidan laser.
- For en signallogg i data/signal_log.json: dagens signaler sparas och rattas automatiskt
  nar utfallet ar kant.

Om en hamtning misslyckas anvands den sparade historiken och felet sparas i status.

Kor:  python3 scripts/update.py            (hamtar ny data)
      python3 scripts/update.py --offline  (raknar bara pa sparad historik)
Endast Pythons standardbibliotek behovs.
"""
import datetime
import gzip
import json
import math
import os
import sys
import time
import urllib.parse
import urllib.request
import zoneinfo

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
HIST = os.path.join(ROOT, "data", "history")
LOG_PATH = os.path.join(ROOT, "data", "signal_log.json.gz")
STATUS_PATH = os.path.join(ROOT, "data", "status.json")
OUT_PATH = os.path.join(ROOT, "docs", "data", "stats.json")

TZ = zoneinfo.ZoneInfo("Europe/Stockholm")
NY = zoneinfo.ZoneInfo("America/New_York")
NOW = datetime.datetime.now(TZ)
TODAY = NOW.date()

ASSETS = [
    # key, yahoo symbol, Swedish name, kind
    ("gold", "GC=F", "Guld", "fut"),
    ("oil", "CL=F", "Olja", "fut"),
    ("copper", "HG=F", "Koppar", "fut"),
    ("silver", "SI=F", "Silver", "fut"),
    ("omx", "^OMX", "OMXS30", "omx"),
    ("nvidia", "NVDA", "Nvidia", "us"),
]

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124.0 Safari/537.36")

WINDOW = {  # handelsfonster i svensk tid som statistiken galler (AVA-handel)
    "fut": (8 * 60 + 15, 21 * 60 + 55),
    "omx": (9 * 60, 17 * 60 + 30),
    "us": (None, 21 * 60 + 55),
}


# ------------------------------------------------------------------ hjalp
def hm(m):
    return f"{int(m) // 60:02d}:{int(m) % 60:02d}"


def sgn(x):
    return 1 if x > 0 else (-1 if x < 0 else 0)


def r(x, n=3):
    if x is None:
        return None
    if isinstance(x, float) and (math.isnan(x) or math.isinf(x)):
        return None
    return round(x, n)


def binom_p_ge(k, n):
    if n == 0:
        return None
    return sum(math.comb(n, i) for i in range(k, n + 1)) / 2 ** n


def wilson(k, n, z=1.96):
    if n == 0:
        return [None, None]
    ph = k / n
    den = 1 + z * z / n
    c = (ph + z * z / (2 * n)) / den
    hw = z * math.sqrt(ph * (1 - ph) / n + z * z / (4 * n * n)) / den
    return [c - hw, c + hw]


def median(v):
    v = sorted(v)
    if not v:
        return None
    m = len(v) // 2
    return v[m] if len(v) % 2 else (v[m - 1] + v[m]) / 2


def corr(xs, ys):
    n = len(xs)
    if n < 3:
        return None
    mx, my = sum(xs) / n, sum(ys) / n
    sxy = sum((a - mx) * (b - my) for a, b in zip(xs, ys))
    sxx = sum((a - mx) ** 2 for a in xs)
    syy = sum((b - my) ** 2 for b in ys)
    if sxx == 0 or syy == 0:
        return None
    return sxy / math.sqrt(sxx * syy)


def read_json(path, default=None):
    try:
        if path.endswith(".gz"):
            with gzip.open(path, "rt", encoding="utf-8") as f:
                return json.load(f)
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return default


def write_json(path, obj, gz=False):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    data = json.dumps(obj, ensure_ascii=False, separators=(",", ":"), default=str)
    if gz:
        with gzip.GzipFile(tmp, "wb", mtime=0) as f:
            f.write(data.encode("utf-8"))
    else:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(data)
    os.replace(tmp, path)


def read_gz(path):
    try:
        with gzip.open(path, "rt", encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


# ------------------------------------------------------------------ hamtning
def fetch(sym, interval, rng):
    last = None
    for host in ("query1", "query2", "query1"):
        url = (f"https://{host}.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}"
               f"?interval={interval}&range={rng}&includePrePost=true")
        try:
            req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "application/json"})
            with urllib.request.urlopen(req, timeout=30) as resp:
                raw = resp.read()
            res = json.loads(raw)["chart"]["result"][0]
            if not res.get("timestamp"):
                raise ValueError("tomt svar")
            return res
        except Exception as e:  # noqa
            last = e
            time.sleep(2)
    raise RuntimeError(f"{type(last).__name__}: {last}")


def extract_bars(res):
    q = res["indicators"]["quote"][0]
    out = []
    for i, t in enumerate(res["timestamp"]):
        o, h, l, c = q["open"][i], q["high"][i], q["low"][i], q["close"][i]
        if None in (o, h, l, c):
            continue
        v = q["volume"][i] if q.get("volume") else None
        out.append([int(t), r(o, 5), r(h, 5), r(l, 5), r(c, 5), v])
    return out


def extract_daily(res):
    q = res["indicators"]["quote"][0]
    tzname = res["meta"].get("exchangeTimezoneName") or "Europe/Stockholm"
    tz = zoneinfo.ZoneInfo(tzname)
    out = {}
    for i, t in enumerate(res["timestamp"]):
        c = q["close"][i]
        if c is None:
            continue
        d = datetime.datetime.fromtimestamp(t, tz).date().isoformat()
        out[d] = [r(q["open"][i], 5) if q["open"][i] is not None else None, r(c, 5)]
    return out


def update_history(key, sym, offline, status):
    path = os.path.join(HIST, f"{key}.json.gz")
    hist = read_gz(path) or {"symbol": sym, "bars": [], "daily": {}}
    st = status.setdefault("assets", {}).setdefault(key, {})
    errors = []
    fetched = False
    if not offline:
        try:
            bars = extract_bars(fetch(sym, "5m", "60d"))
            merged = {b[0]: b for b in hist.get("bars", [])}
            for b in bars:
                merged[b[0]] = b  # nyare hamtning ersatter samma tidsstampel
            hist["bars"] = [merged[t] for t in sorted(merged)]
            fetched = True
        except Exception as e:
            errors.append(f"5-minutersdata: {e}")
        try:
            daily = extract_daily(fetch(sym, "1d", "2y"))
            hist.setdefault("daily", {}).update(daily)
            fetched = True
        except Exception as e:
            errors.append(f"dagsdata: {e}")
        if fetched and not errors:
            st["last_success"] = NOW.strftime("%Y-%m-%d %H:%M")
        if fetched:
            write_json(path, hist, gz=True)
    st["last_attempt"] = NOW.strftime("%Y-%m-%d %H:%M")
    if errors:
        st["last_error"] = "; ".join(errors)
        st["last_error_at"] = NOW.strftime("%Y-%m-%d %H:%M")
        st["ok"] = False
    elif not offline:
        st["ok"] = True
        st.pop("last_error", None)
        st.pop("last_error_at", None)
    st["bars"] = len(hist.get("bars", []))
    if hist.get("bars"):
        st["history_from"] = datetime.datetime.fromtimestamp(hist["bars"][0][0], TZ).strftime("%Y-%m-%d")
        st["history_to"] = datetime.datetime.fromtimestamp(hist["bars"][-1][0], TZ).strftime("%Y-%m-%d %H:%M")
    return hist, errors


# ------------------------------------------------------------------ dagar
def us_open_minute(d):
    """USA-borsens oppning (09:30 New York) i minuter svensk tid for datum d."""
    t = datetime.datetime(d.year, d.month, d.day, 9, 30, tzinfo=NY).astimezone(TZ)
    return t.hour * 60 + t.minute


def us_premarket_start(d):
    t = datetime.datetime(d.year, d.month, d.day, 4, 0, tzinfo=NY).astimezone(TZ)
    return t.hour * 60 + t.minute


def make_bars(hist):
    out = []
    for row in hist.get("bars", []):
        t, o, h, l, c = row[:5]
        b_v = row[5] if len(row) > 5 else None
        dt = datetime.datetime.fromtimestamp(t, TZ)
        out.append(dict(ts=t, dt=dt, d=dt.date(), m=dt.hour * 60 + dt.minute, o=o, h=h, l=l, c=c, v=b_v))
    return out


def build_days(kind, bars):
    byday = {}
    for b in bars:
        byday.setdefault(b["d"], []).append(b)
    days = []
    for d in sorted(byday):
        if d.weekday() >= 5:
            continue
        db = sorted(byday[d], key=lambda b: b["m"])
        uo = us_open_minute(d)
        if kind == "us":
            s = uo
            e = min(WINDOW["us"][1], uo + 390)  # AVA stanger 21:55, USA 16:00 New York
            pre_start = us_premarket_start(d)
            pre = [b for b in db if pre_start <= b["m"] < s]
        else:
            s, e = WINDOW[kind]
            pre = []
        sb = [b for b in db if s <= b["m"] < e]
        if kind == "us":
            # bara ordinarie handel (till 16:00 New York), inte efterhandel
            sb = [b for b in sb if b["dt"].astimezone(NY).hour * 60 + b["dt"].astimezone(NY).minute < 16 * 60]
        if not sb and not (kind == "us" and pre and d == TODAY):
            continue
        if not sb:
            days.append(dict(d=d, s=s, e=e, uo=uo, bars=[], pre=pre, complete=False, last=pre[-1]["m"] + 5))
            continue
        last_end = sb[-1]["m"] + 5
        complete = last_end >= e - 5 and sb[0]["m"] <= s + 5
        if kind == "omx" and last_end < 17 * 60:
            complete = False
        if kind == "fut" and last_end < 21 * 60:
            complete = False
        # pagaende dag ar aldrig komplett
        if kind == "us":
            ny_last = sb[-1]["dt"].astimezone(NY)
            if ny_last.hour * 60 + ny_last.minute < 15 * 60 + 50:
                complete = False  # halv dag
            # Halv dag med stangning 13:00 New York (till exempel 27 november och 24 december):
            # efterhandeln har volym 0 i Yahos data. Klipp bort den och rakna dagen som ofullstandig.
            vols = [b.get("v") for b in sb]
            if any(v is not None for v in vols):
                idx = len(sb)
                zeros = 0
                for j in range(len(sb) - 1, -1, -1):
                    if (sb[j].get("v") or 0) == 0:
                        zeros += 1
                        idx = j
                    else:
                        break
                if zeros >= 3 and idx < len(sb):
                    sb = sb[:idx]
                    complete = False
                    if not sb:
                        continue
                    last_end = sb[-1]["m"] + 5
        if d == TODAY and NOW.hour * 60 + NOW.minute < e + 5:
            complete = False
        if d > TODAY:
            continue
        days.append(dict(d=d, s=s, e=e, uo=uo, bars=sb, pre=pre, complete=complete, last=last_end))
    return days


def price_at(bars, m):
    """Pris vid tidpunkt m: oppning av stapeln som borjar m, annars stangning av senaste stapel fore m."""
    for b in bars:
        if b["m"] == m:
            return b["o"]
    prev = [b for b in bars if b["m"] < m]
    return prev[-1]["c"] if prev else None


def open_price(x):
    return price_at(x["bars"], x["s"]) or x["bars"][0]["o"]


def close_price(x):
    return x["bars"][-1]["c"]


def pre_us_start_price(kind, x):
    """Startpris for rorelsen fore USA-oppningen."""
    if kind == "us":
        return x["pre"][0]["o"] if x["pre"] else None
    return open_price(x)


# ------------------------------------------------------------------ halvtimmar
def slot_edges(kind, opens):
    if kind == "fut":
        return list(range(8 * 60 + 15, 21 * 60 + 46, 30)) + [21 * 60 + 55]
    if kind == "omx":
        return list(range(9 * 60, 17 * 60 + 31, 30))
    # Nvidia: forhandel fran 10:00 (09:00 vid olika sommartid) till 21:55
    start = min([us_premarket_start(d) for d in opens] or [10 * 60])
    start = start - start % 30
    return list(range(start, 21 * 60 + 31, 30)) + [21 * 60 + 55]


def time_profile(kind, days):
    comp = [x for x in days if x["complete"]]
    ed = slot_edges(kind, [x["d"] for x in comp])
    slots = {}
    order = []
    nhi, nlo, nhl = {}, {}, {}
    nd = len(comp)
    for x in comp:
        allb = sorted(x["pre"] + x["bars"], key=lambda b: b["m"]) if kind == "us" else x["bars"]
        for a, b in zip(ed[:-1], ed[1:]):
            lab = f"{hm(a)}-{hm(b)}"
            if lab not in slots:
                slots[lab] = []
                order.append(lab)
            inb = [q for q in allb if a <= q["m"] < b]
            if not inb:
                continue
            p0 = price_at(allb, a) or inb[0]["o"]
            p1 = inb[-1]["c"]
            if not p0:
                continue
            slots[lab].append(((p1 / p0 - 1) * 100, (max(q["h"] for q in inb) - min(q["l"] for q in inb)) / p0 * 100))
        hb = max(x["bars"], key=lambda q: q["h"])
        lb = min(x["bars"], key=lambda q: q["l"])
        labs = set()
        for q, dct in ((hb, nhi), (lb, nlo)):
            for a, b in zip(ed[:-1], ed[1:]):
                if a <= q["m"] < b:
                    lab = f"{hm(a)}-{hm(b)}"
                    dct[lab] = dct.get(lab, 0) + 1
                    labs.add(lab)
        for lab in labs:
            nhl[lab] = nhl.get(lab, 0) + 1
    prof = []
    for lab in order:
        v = slots[lab]
        if not v:
            continue
        n = len(v)
        up = sum(1 for t in v if t[0] > 0)
        dn = sum(1 for t in v if t[0] < 0)
        a_ = int(lab.split("-")[0][:2]) * 60 + int(lab.split("-")[0][3:])
        prof.append(dict(
            slot=lab, n=n,
            avg_abs=r(sum(abs(t[0]) for t in v) / n),
            avg_range=r(sum(t[1] for t in v) / n),
            avg_signed=r(sum(t[0] for t in v) / n, 4),
            up=up, down=dn, flat=n - up - dn,
            share_up=r(up / n), share_down=r(dn / n),
            share_high=r(nhi.get(lab, 0) / nd) if nd else None,
            share_low=r(nlo.get(lab, 0) / nd) if nd else None,
            share_high_or_low=r(nhl.get(lab, 0) / nd) if nd else None,
            premarket=(kind == "us" and a_ < 15 * 60 + 30 and a_ < (min(x["s"] for x in comp) if comp else 930)),
        ))
    # formiddag/forhandel-markering for Nvidia: fore oppningen
    if kind == "us":
        for p in prof:
            a_ = int(p["slot"][:2]) * 60 + int(p["slot"][3:5])
            p["premarket"] = a_ < 15 * 60 + 30
    return prof, nd


# ------------------------------------------------------------------ regler
RULES = {
    "week_trend": dict(
        name="Veckotrenden fortsätter",
        desc="Om stängningen i går var högre än fem handelsdagar tidigare antas dagen gå upp, annars ner. Dagen mäts från öppning till stängning i handelsfönstret.",
        when="Känd före dagens öppning."),
    "prev_day": dict(
        name="Gårdagen fortsätter",
        desc="Om gårdagen gick upp (öppning till stängning) antas dagen gå upp, annars ner.",
        when="Känd före dagens öppning."),
    "gap": dict(
        name="Gapet fortsätter",
        desc="Om öppningen ligger över föregående dags stängning antas dagen gå upp från öppning till stängning, annars ner.",
        when="Känd vid dagens öppning."),
    "first_hour": dict(
        name="Första timmen fortsätter",
        desc="Riktningen under dagens första timme antas fortsätta fram till dagens slut.",
        when="Känd en timme efter öppning."),
    "morning": dict(
        name="Morgonen fortsätter",
        desc="Riktningen från öppning till 12:00 (Nvidia: från öppning till två timmar efter öppning) antas fortsätta fram till dagens slut.",
        when="Känd 12:00 (Nvidia 17:30)."),
    "orb": dict(
        name="Utbrott ur öppningsintervallet",
        desc="Första 30 minuterna sätter ett intervall. Stänger en 5-minutersstapel över intervallet antas uppgång, under intervallet nedgång, fram till dagens slut.",
        when="Känd när första utbrottet sker, tidigast 30 minuter efter öppning."),
    "pre_us": dict(
        name="Före USA-öppningen fortsätter efter",
        desc="Riktningen från dagens start fram till USA-börsens öppning (normalt 15:30, 14:30 när USA och Europa har olika sommartid; för Nvidia förhandeln) antas fortsätta från USA-öppningen till dagens slut.",
        when="Känd vid USA-börsens öppning."),
    "clear_trend": dict(
        name="Tydlig trend före USA-öppningen fortsätter",
        desc="Om rörelsen fram till USA-öppningen är minst så stor som medianen för den rörelsen (en tydlig trend) antas den fortsätta från USA-öppningen till dagens slut.",
        when="Känd vid USA-börsens öppning."),
}
RULE_ORDER = ["week_trend", "prev_day", "gap", "first_hour", "morning", "orb", "pre_us", "clear_trend"]


def day_context(kind, days, idx):
    """Tidigare kompletta dagar fore days[idx]."""
    return [y for y in days[:idx] if y["complete"]]


def compute_rule_events(kind, days):
    """For varje dag: signaler per regel med tidpunkt da signalen blev kand, samt utfall nar det ar kant.
    Returnerar lista av dict per dag: {date, complete, signals:{rule: dict(pred, known_at, outcome, ret, ...)}}"""
    out = []
    closes = [(x["d"], close_price(x)) for x in days if x["complete"]]
    for i, x in enumerate(days):
        s, e, sb = x["s"], x["e"], x["bars"]
        if not sb:
            out.append(dict(date=x["d"], complete=False, signals={}, day=x))
            continue
        p_s = open_price(x)
        p_e = close_price(x)
        day_done = x["complete"]
        prevs = day_context(kind, days, i)
        prev = prevs[-1] if prevs else None
        sig = {}
        day_dir = sgn(p_e - p_s) if day_done else None
        day_ret = (p_e / p_s - 1) * 100

        def add(rule, pred, known_at, outcome, ret, extra=None):
            if not pred:
                return
            d = dict(pred=pred, known_at=known_at, outcome=outcome if outcome else None,
                     ret=r(pred * ret, 4) if (ret is not None and outcome is not None) else None)
            if extra:
                d.update(extra)
            sig[rule] = d

        # veckotrend
        prior = [(dd, c) for dd, c in closes if dd < x["d"]]
        if len(prior) >= 6:
            tr = sgn(prior[-1][1] - prior[-6][1])
            add("week_trend", tr, hm(s), day_dir, day_ret,
                dict(week_pct=r((prior[-1][1] / prior[-6][1] - 1) * 100, 2)))
        if prev is not None:
            pc = close_price(prev)
            pd_ = sgn(pc - open_price(prev))
            add("prev_day", pd_, hm(s), day_dir, day_ret)
            g = sgn(p_s - pc)
            add("gap", g, hm(s), day_dir, day_ret, dict(gap_pct=r((p_s / pc - 1) * 100, 2)))
        # forsta timmen
        if x["last"] >= s + 60:
            p_1h = price_at(sb, s + 60)
            if p_1h:
                add("first_hour", sgn(p_1h - p_s), hm(s + 60), sgn(p_e - p_1h) if day_done else None,
                    (p_e / p_1h - 1) * 100, dict(move_pct=r((p_1h / p_s - 1) * 100, 2)))
        m_end = 12 * 60 if kind != "us" else s + 120
        if m_end < e - 30 and x["last"] >= m_end:
            p_m = price_at(sb, m_end)
            if p_m:
                add("morning", sgn(p_m - p_s), hm(m_end), sgn(p_e - p_m) if day_done else None,
                    (p_e / p_m - 1) * 100, dict(move_pct=r((p_m / p_s - 1) * 100, 2)))
        # utbrott
        orb = [b for b in sb if b["m"] < s + 30]
        if orb and x["last"] >= s + 30:
            hi = max(b["h"] for b in orb)
            lo = min(b["l"] for b in orb)
            broke = False
            for b in sb:
                if b["m"] < s + 30:
                    continue
                br = 1 if b["c"] > hi else (-1 if b["c"] < lo else 0)
                if br:
                    broke = True
                    add("orb", br, hm(b["m"] + 5), sgn(p_e - b["c"]) if day_done else None,
                        (p_e / b["c"] - 1) * 100, dict(break_price=b["c"]))
                    break
            if not broke:
                sig["orb"] = dict(pred=0, known_at=None, outcome=None, ret=None, no_break=True)
        # fore USA-oppningen
        uo = x["uo"]
        if sb and ((kind == "us" and x["pre"]) or (kind != "us" and s < uo < e and x["last"] >= uo)):
            p0 = pre_us_start_price(kind, x)
            pu = open_price(x) if kind == "us" else price_at(sb, uo)
            if p0 and pu:
                pre_pct = (pu / p0 - 1) * 100
                post_dir = sgn(p_e - pu) if day_done else None
                add("pre_us", sgn(pu - p0), hm(uo), post_dir, (p_e / pu - 1) * 100,
                    dict(move_pct=r(pre_pct, 3), post_pct=r((p_e / pu - 1) * 100, 3)))
        out.append(dict(date=x["d"], complete=day_done, signals=sig, day=x))
    return out


def add_clear_trend(events, threshold):
    for ev in events:
        pu = ev["signals"].get("pre_us")
        if not pu or threshold is None:
            continue
        if abs(pu.get("move_pct") or 0) >= threshold:
            ev["signals"]["clear_trend"] = dict(pu, threshold=r(threshold, 3))


def split_days(comp_dates):
    n = len(comp_dates)
    k = int(round(n * 2 / 3))
    if n >= 3:
        k = max(1, min(n - 1, k))
    return set(comp_dates[:k]), set(comp_dates[k:])


def eval_rule(rows, train, test):
    """rows: list of (date, pred, outcome). Foljer signalen."""
    def st(sel):
        rr = [z for z in rows if z[0] in sel and z[2]]
        n = len(rr)
        k = sum(1 for z in rr if z[1] == z[2])
        ups = sum(1 for z in rr if z[2] > 0)
        return n, k, ups
    ntr, ktr, _ = st(train)
    nte, kte, upte = st(test)
    res = dict(
        train=dict(hits=ktr, n=ntr, hit=r(ktr / ntr) if ntr else None),
        test=dict(hits=kte, n=nte, hit=r(kte / nte) if nte else None),
        all=dict(hits=ktr + kte, n=ntr + nte, hit=r((ktr + kte) / (ntr + nte)) if (ntr + nte) else None),
    )
    lo, hi = wilson(kte, nte)
    res["test"]["ci"] = [r(lo), r(hi)]
    p = binom_p_ge(kte, nte) if nte else None
    res["test"]["p"] = r(p, 4)
    # jamforelse: basta fasta riktning i testdelen (upp eller ner), samt 50 procent
    base = max(upte, nte - upte) / nte if nte else None
    res["test"]["baseline_majority"] = r(base)
    res["test"]["outcome_up_share"] = r(upte / nte) if nte else None
    # val av riktning pa traningsdelen: folj eller gor tvartom
    mode = 1 if (ntr == 0 or ktr / ntr >= 0.5) else -1
    res["mode"] = mode
    if mode == -1:
        res["test_opposite"] = dict(hits=nte - kte, n=nte, hit=r((nte - kte) / nte) if nte else None)
        lo2, hi2 = wilson(nte - kte, nte)
        res["test_opposite"]["ci"] = [r(lo2), r(hi2)]
    # dom
    if nte < 10:
        verdict = "for_fa"
        text = "För få testdagar för att bedöma."
    else:
        hit = kte / nte
        if lo is not None and lo > 0.5 and hit > (base or 0):
            verdict = "battre"
            text = "Träffade oftare än slumpen i testdelen. Det kan ändå vara tillfälligt, särskilt eftersom flera regler testas samtidigt."
        elif hit > 0.5:
            verdict = "osaker"
            text = "Något över 50 procent i testdelen, men inte säkert bättre än slumpen."
        else:
            verdict = "slump"
            text = "Inte bättre än slumpen i testdelen."
        if mode == -1:
            oh = (nte - kte) / nte
            olo = res["test_opposite"]["ci"][0]
            if olo is not None and olo > 0.5 and oh > (base or 0):
                text += " Att göra tvärtom (valt på träningsdelen) träffade oftare än slumpen i testdelen, men det kan vara tillfälligt."
            else:
                text += " Att göra tvärtom, som träningsdelen antydde, var inte säkert bättre än slumpen i testdelen."
    res["verdict"] = verdict
    res["verdict_text"] = text
    return res


# ------------------------------------------------------------------ fore USA-oppningen, detaljer
def pre_us_detail(events, train, test, kind):
    rows = []
    for ev in events:
        pu = ev["signals"].get("pre_us")
        if not pu or not ev["complete"] or pu.get("post_pct") is None:
            continue
        rows.append((ev["date"], pu.get("move_pct"), pu.get("post_pct")))
    def block(sel):
        rr = [z for z in rows if sel is None or z[0] in sel]
        up = [z for z in rr if z[1] > 0]
        dn = [z for z in rr if z[1] < 0]
        def share(lst, cond):
            lst2 = [z for z in lst if z[2] != 0]
            return dict(n=len(lst2), k=sum(1 for z in lst2 if cond(z)))
        a = share(up, lambda z: z[2] > 0)
        b = share(dn, lambda z: z[2] < 0)
        same = a["k"] + b["k"]
        tot = a["n"] + b["n"]
        return dict(
            n=len(rr),
            pre_up_then_up=a, pre_down_then_down=b,
            continued=dict(k=same, n=tot, share=r(same / tot) if tot else None),
            avg_post_after_up=r(sum(z[2] for z in up) / len(up)) if up else None,
            avg_post_after_down=r(sum(z[2] for z in dn) / len(dn)) if dn else None,
            corr=r(corr([z[1] for z in rr], [z[2] for z in rr])),
        )
    return dict(all=block(None), train=block(train), test=block(test),
                from_label=("förhandelns start" if kind == "us" else "dagens start"))


# ------------------------------------------------------------------ tydliga trender under dagen
def trend_detail(kind, days, train):
    """Tydlig trend: vid en kontrollpunkt har kursen rort sig minst lika mycket som medianen
    av den rorelsen (medianen raknas pa traningsdelen). Sedan mats om rorelsen fortsatt eller
    vant fran kontrollpunkten till dagens slut. Dessutom: trenddagar i efterhand."""
    comp = [x for x in days if x["complete"]]
    checks = []
    if kind != "us":
        checks.append(("12:00", lambda x: 12 * 60))
    checks.append(("usa", lambda x: x["uo"]))
    if kind == "us":
        checks.append(("oppning_plus_2h", lambda x: x["s"] + 120))
    out = []
    for name, fn in checks:
        rows = []
        for x in comp:
            c = fn(x)
            if not (x["s"] < c < x["e"] - 30):
                continue
            pc = price_at(x["bars"], c)
            p0 = open_price(x)
            pe = close_price(x)
            if not pc or not p0:
                continue
            rows.append((x["d"], (pc / p0 - 1) * 100, (pe / pc - 1) * 100, c))
        thr = median([abs(z[1]) for z in rows if z[0] in train])
        if thr is None:
            continue
        def summarize(sel):
            rr = [z for z in rows if z[0] in sel]
            clear = [z for z in rr if abs(z[1]) >= thr and z[1] != 0]
            weak = [z for z in rr if abs(z[1]) < thr and z[1] != 0]
            def cont(lst):
                lst = [z for z in lst if z[2] != 0]
                k = sum(1 for z in lst if sgn(z[1]) == sgn(z[2]))
                return dict(continued=k, reversed=len(lst) - k, n=len(lst), share_continued=r(k / len(lst)) if lst else None)
            cu = cont([z for z in clear if z[1] > 0])
            cd = cont([z for z in clear if z[1] < 0])
            return dict(days=len(rr), clear=cont(clear), clear_up=cu, clear_down=cd, weak=cont(weak))
        label = {"12:00": "12:00", "usa": "USA-börsens öppning", "oppning_plus_2h": "två timmar efter öppning"}[name]
        out.append(dict(checkpoint=name, label=label, threshold_pct=r(thr, 3),
                        all=summarize(set(z[0] for z in rows)),
                        train=summarize(train), test=summarize(set(z[0] for z in rows) - train)))
    # trenddagar i efterhand: stangning nara dagens hogsta eller lagsta och tydlig rorelse
    eff = []
    for x in comp:
        p0, pe = open_price(x), close_price(x)
        hi = max(b["h"] for b in x["bars"])
        lo = min(b["l"] for b in x["bars"])
        if hi <= lo:
            continue
        pos = (pe - lo) / (hi - lo)
        move = (pe / p0 - 1) * 100
        eff.append((x["d"], move, pos))
    mthr = median([abs(z[1]) for z in eff if z[0] in train])
    up_days = [z for z in eff if mthr is not None and z[1] >= mthr and z[2] >= 0.75]
    dn_days = [z for z in eff if mthr is not None and z[1] <= -mthr and z[2] <= 0.25]
    trend_days = dict(
        n=len(eff), threshold_pct=r(mthr, 3),
        up=len(up_days), down=len(dn_days),
        share=r((len(up_days) + len(dn_days)) / len(eff)) if eff else None,
        desc="En trenddag i efterhand: dagen stängde minst så långt från öppningen som medianen, och stängningen låg i den översta fjärdedelen av dagens intervall (upp) eller den nedersta (ner).",
    )
    return out, trend_days


# ------------------------------------------------------------------ nulage
def current_state(kind, days, events):
    today = [x for x in days if x["d"] == TODAY]
    comp = [x for x in days if x["complete"] and x["d"] < TODAY]
    out = dict(date=str(TODAY), weekday=TODAY.weekday(), us_open=hm(us_open_minute(TODAY)))
    if comp:
        prev = comp[-1]
        out["prev"] = dict(date=str(prev["d"]), close=close_price(prev),
                           pct=r((close_price(prev) / open_price(prev) - 1) * 100, 2),
                           dir=sgn(close_price(prev) - open_price(prev)))
        if len(comp) >= 6:
            c1, c6 = close_price(comp[-1]), close_price(comp[-6])
            out["week"] = dict(from_date=str(comp[-6]["d"]), to_date=str(comp[-1]["d"]),
                               pct=r((c1 / c6 - 1) * 100, 2), dir=sgn(c1 - c6))
    done_today = [x for x in days if x["d"] == TODAY and x["complete"]]
    if done_today:
        seq = comp + done_today
        if len(seq) >= 6:
            c1, c6 = close_price(seq[-1]), close_price(seq[-6])
            out["week_next"] = dict(from_date=str(seq[-6]["d"]), to_date=str(seq[-1]["d"]),
                                    pct=r((c1 / c6 - 1) * 100, 2), dir=sgn(c1 - c6))
    ev = [e for e in events if e["date"] == TODAY]
    if ev:
        out["signals"] = {k: v for k, v in ev[0]["signals"].items()}
    if today:
        x = today[0]
        sb = x["bars"]
        if sb:
            p_s = open_price(x)
            last = sb[-1]
            now_m = NOW.hour * 60 + NOW.minute
            t = dict(start=hm(x["s"]), end=hm(x["e"]), us_open=hm(x["uo"]), open=p_s, last=last["c"],
                     last_time=hm(min(last["m"] + 5, now_m)),
                     pct=r((last["c"] / p_s - 1) * 100, 2), complete=x["complete"],
                     high=max(b["h"] for b in sb), low=min(b["l"] for b in sb))
            if kind == "us" and x["pre"]:
                p0 = x["pre"][0]["o"]
                t["premarket_start"] = hm(x["pre"][0]["m"])
                t["pre_us_pct"] = r((p_s / p0 - 1) * 100, 2)
                t["since_us_open_pct"] = t["pct"]
            elif x["s"] < x["uo"] < x["e"]:
                if x["last"] >= x["uo"]:
                    pu = price_at(sb, x["uo"])
                    t["pre_us_pct"] = r((pu / p_s - 1) * 100, 2)
                    t["since_us_open_pct"] = r((last["c"] / pu - 1) * 100, 2)
                else:
                    out["pre_us_so_far"] = dict(pct=r((last["c"] / p_s - 1) * 100, 2), until=hm(x["uo"]))
            out["today"] = t
        elif x["pre"]:
            p0 = x["pre"][0]["o"]
            out["before_open"] = True
            out["pre_us_so_far"] = dict(pct=r((x["pre"][-1]["c"] / p0 - 1) * 100, 2), until=hm(x["uo"]),
                                       start=hm(x["pre"][0]["m"]), last=x["pre"][-1]["c"])
    out["opening_gap"] = opening_gap_info(kind, days)
    return out


def opening_gap_info(kind, days):
    """Beskrivande jamforelse med foregaende kompletta dag. Anvands inte i handelsreglerna."""
    today = [x for x in days if x["d"] == TODAY]
    comp = [x for x in days if x["complete"] and x["d"] < TODAY]
    if not today or not comp:
        return None
    x = today[0]
    prev = comp[-1]
    pc = close_price(prev)
    if not pc:
        return None
    if x["bars"]:
        value = open_price(x)
        mode = "open"
        when = hm(x["s"])
    elif kind == "us" and x["pre"]:
        last = x["pre"][-1]
        value = last["c"]
        mode = "premarket"
        when = hm(min(last["m"] + 5, NOW.hour * 60 + NOW.minute))
    else:
        return None
    gaps = []
    for i in range(1, len(comp)):
        before = close_price(comp[i - 1])
        if before:
            gaps.append(abs((open_price(comp[i]) / before - 1) * 100))
    typical = median(gaps)
    gap = (value / pc - 1) * 100
    return dict(mode=mode, time=when, price=value, prev_date=str(prev["d"]), prev_close=pc,
                gap_pct=gap, median_abs_pct=typical, n=len(gaps),
                unusual=(abs(gap) >= typical) if typical is not None else None)


# ------------------------------------------------------------------ signallogg
def update_log(log, key, events, run_started):
    entries = log.setdefault("entries", [])
    index = {(e["date"], e["asset"], e["rule"]): e for e in entries}
    log_started = log.setdefault("started", str(TODAY))
    incomplete_past = set()
    for ev in events:
        d = str(ev["date"])
        if not ev["complete"] and ev["date"] < TODAY:
            incomplete_past.add(d)
            continue
        for rule, s in ev["signals"].items():
            k = (d, key, rule)
            ent = index.get(k)
            if ent is None:
                if not s.get("pred"):
                    continue
                # live = signalen registrerades samma dag innan dagens utfall var kant
                live = ev["date"] == TODAY and not ev["complete"]
                if ev["date"] == TODAY and ev["complete"]:
                    live = False
                ent = dict(date=d, asset=key, rule=rule, pred=s["pred"], known_at=s.get("known_at"),
                           recorded=NOW.strftime("%Y-%m-%d %H:%M"),
                           source="live" if live else "historik")
                if s.get("move_pct") is not None:
                    ent["move_pct"] = s["move_pct"]
                entries.append(ent)
                index[k] = ent
            if ent.get("result") in (None, "ej_bedomd") and ev["complete"]:
                if s.get("outcome"):
                    ent["outcome"] = s["outcome"]
                    ent["result"] = "ratt" if s["outcome"] == ent["pred"] else "fel"
                else:
                    ent["outcome"] = 0
                    ent["result"] = "oavgjort"  # kursen slutade oforandrad
                ent["scored"] = NOW.strftime("%Y-%m-%d %H:%M")
                if s.get("ret") is not None:
                    ent["ret_pct"] = s["ret"]
    # tidigare halvdagar bedoms inte
    for ent in entries:
        if ent["asset"] == key and ent["date"] in incomplete_past and ent.get("result") is None:
            ent["result"] = "ej_bedomd"
    entries.sort(key=lambda e: (e["date"], e["asset"], RULE_ORDER.index(e["rule"]) if e["rule"] in RULE_ORDER else 99))


def log_summary(log):
    summ = {}
    for e in log.get("entries", []):
        for src in ("alla", e.get("source", "historik")):
            k = (e["asset"], e["rule"], src)
            s = summ.setdefault(k, dict(right=0, wrong=0, pending=0))
            if e.get("result") == "ratt":
                s["right"] += 1
            elif e.get("result") == "fel":
                s["wrong"] += 1
            elif e.get("result") in (None,):
                s["pending"] += 1
            else:
                s[e["result"]] = s.get(e["result"], 0) + 1
    out = {}
    for (a, rule, src), s in summ.items():
        n = s["right"] + s["wrong"]
        out.setdefault(a, {}).setdefault(rule, {})[src] = dict(
            right=s["right"], wrong=s["wrong"], pending=s["pending"], n=n,
            hit=r(s["right"] / n) if n else None)
    return out


# ------------------------------------------------------------------ huvudprogram
def main():
    offline = "--offline" in sys.argv
    os.makedirs(HIST, exist_ok=True)
    status = read_json(STATUS_PATH, {}) or {}
    status["last_attempt"] = NOW.strftime("%Y-%m-%d %H:%M")
    log = read_json(LOG_PATH, None) or {"entries": []}
    prev_out = read_json(OUT_PATH, None)
    result = dict(
        generated=NOW.strftime("%Y-%m-%d %H:%M"),
        timezone="Europe/Stockholm",
        note="Statistik över tidigare kursrörelser. Inte rådgivning och ingen prognos.",
        assets={},
    )
    any_ok = False
    failures = []
    for key, sym, name, kind in ASSETS:
        hist, errors = update_history(key, sym, offline, status)
        if errors:
            failures.append(f"{name}: " + "; ".join(errors))
        if not hist.get("bars"):
            failures.append(f"{name}: ingen sparad historik")
            if prev_out and key in prev_out.get("assets", {}):
                result["assets"][key] = prev_out["assets"][key]
            continue
        any_ok = True
        bars = make_bars(hist)
        days = build_days(kind, bars)
        comp = [x for x in days if x["complete"]]
        comp_dates = [x["d"] for x in comp]
        train, test = split_days(comp_dates)
        events = compute_rule_events(kind, days)
        # troskel for tydlig trend: median av absolut rorelse fran start till USA-oppningen, pa traningsdelen
        pre_moves = [abs(ev["signals"]["pre_us"]["move_pct"]) for ev in events
                     if ev["complete"] and ev["date"] in train and "pre_us" in ev["signals"]
                     and ev["signals"]["pre_us"].get("move_pct") is not None]
        thr = median(pre_moves)
        add_clear_trend(events, thr)
        rules = {}
        for rid in RULE_ORDER:
            rows = []
            for ev in events:
                s = ev["signals"].get(rid)
                if s and s.get("pred") and ev["complete"] and s.get("outcome"):
                    rows.append((ev["date"], s["pred"], s["outcome"]))
            e = eval_rule(rows, train, test)
            e.update(RULES[rid])
            rules[rid] = e
        prof, nd = time_profile(kind, days)
        trends, trend_days = trend_detail(kind, days, train)
        ups = [x for x in comp if sgn(close_price(x) - open_price(x)) > 0]
        nonzero = [x for x in comp if sgn(close_price(x) - open_price(x)) != 0]
        update_log(log, key, events, NOW)
        cur = current_state(kind, days, events)
        result["assets"][key] = dict(
            name=name, symbol=sym, kind=kind,
            window=dict(start=hm(days[-1]["s"]) if days else None, end=hm(days[-1]["e"]) if days else None),
            n_days=len(comp), first_day=str(comp_dates[0]) if comp else None, last_day=str(comp_dates[-1]) if comp else None,
            excluded=[str(x["d"]) for x in days if not x["complete"] and x["d"] < TODAY],
            train=dict(first=str(min(train)) if train else None, last=str(max(train)) if train else None, n=len(train)),
            test=dict(first=str(min(test)) if test else None, last=str(max(test)) if test else None, n=len(test)),
            baseline=dict(up=len(ups), n=len(nonzero), share_up=r(len(ups) / len(nonzero)) if nonzero else None),
            us_open_today=hm(us_open_minute(TODAY)),
            dst_mismatch_days=sum(1 for x in comp if x["uo"] != 15 * 60 + 30),
            profile=prof, profile_days=nd,
            pre_us=pre_us_detail(events, train, test, kind),
            trends=trends, trend_days=trend_days,
            clear_threshold_pct=r(thr, 3),
            rules=rules,
            current=cur,
            history_bars=len(hist.get("bars", [])),
        )
    # sammanslaget over alla tillgangar
    pooled = {}
    for rid in RULE_ORDER:
        p = dict(name=RULES[rid]["name"], train_hits=0, train_n=0, test_hits=0, test_n=0)
        for a in result["assets"].values():
            e = a["rules"].get(rid)
            if not e:
                continue
            p["train_hits"] += e["train"]["hits"]; p["train_n"] += e["train"]["n"]
            p["test_hits"] += e["test"]["hits"]; p["test_n"] += e["test"]["n"]
        p["test_hit"] = r(p["test_hits"] / p["test_n"]) if p["test_n"] else None
        lo, hi = wilson(p["test_hits"], p["test_n"])
        p["test_ci"] = [r(lo), r(hi)]
        if p["test_n"] < 10:
            p["verdict"] = "for_fa"
        elif lo is not None and lo > 0.5:
            p["verdict"] = "battre"
        elif p["test_hit"] and p["test_hit"] > 0.5:
            p["verdict"] = "osaker"
        else:
            p["verdict"] = "slump"
        pooled[rid] = p
    result["pooled"] = pooled
    result["rule_order"] = RULE_ORDER
    result["n_tests"] = sum(len(a["rules"]) for a in result["assets"].values())
    bonf = 0.05 / max(1, result["n_tests"])
    result["bonferroni"] = r(bonf, 5)
    for a in result["assets"].values():
        for e in a["rules"].values():
            if e["verdict"] == "battre":
                pv = binom_p_ge(e["test"]["hits"], e["test"]["n"])
                if pv is None or pv >= bonf:
                    e["verdict"] = "osaker"
                    e["verdict_text"] = ("Träffade oftare än slumpen i testdelen, men inte tillräckligt tydligt när man tar hänsyn till att "
                                         f"{result['n_tests']} regler testas samtidigt. Kan vara slump.")
    # Certifikatuppskattningar ar fristaende och far inte stoppa resten av uppdateringen.
    for asset in result["assets"].values():
        asset.pop("certificates", None)
    if not offline:
        try:
            sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
            import certificates
            cert_cache_path = os.path.join(ROOT, "data", "avanza_cache.json")
            cert_cache = read_json(cert_cache_path, {})
            cert_results, new_cert_cache = certificates.collect(NOW, cert_cache)
            for key, value in cert_results.items():
                if key in result["assets"]:
                    result["assets"][key]["certificates"] = value
            new_cert_cache["assets"] = dict(sorted(new_cert_cache["assets"].items()))
            if new_cert_cache != cert_cache:
                write_json(cert_cache_path, new_cert_cache)
        except Exception as e:
            print(f"Avanza: {type(e).__name__}: {e}", file=sys.stderr)

    if failures:
        status["failures"] = failures
    else:
        status.pop("failures", None)
    if any_ok and not offline:
        status["last_success"] = NOW.strftime("%Y-%m-%d %H:%M")
    status["last_run_offline"] = offline
    result["status"] = status
    result["signal_log"] = dict(
        started=log.get("started"),
        summary=log_summary(log),
        entries=[e for e in log.get("entries", []) if e["date"] >= (TODAY - datetime.timedelta(days=45)).isoformat()],
        total=len(log.get("entries", [])),
    )
    write_json(LOG_PATH, log, gz=True)
    write_json(STATUS_PATH, status)
    if result["assets"]:
        write_json(OUT_PATH, result)
    print("skrev", OUT_PATH)
    for f in failures:
        print("FEL:", f, file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
