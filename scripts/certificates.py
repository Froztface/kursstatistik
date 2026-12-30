"""Uppskattade priser for AVA-certifikat, baserade pa Avanzas publika data."""
import concurrent.futures
import datetime
import json
import math
import re
import sys
import threading
import time
import urllib.error
import urllib.request
import zoneinfo

TZ = zoneinfo.ZoneInfo("Europe/Stockholm")
NY = zoneinfo.ZoneInfo("America/New_York")
NAMES = {"gold": "GULD", "oil": "OLJA", "copper": "KOPPAR", "silver": "SILVER"}


def positive(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x) and x > 0


def when(ms):
    return datetime.datetime.fromtimestamp(ms / 1000, TZ)


def minutes(dt):
    return dt.hour * 60 + dt.minute


def same(a, b, tolerance=1e-6):
    return positive(a) and positive(b) and abs(a - b) <= max(tolerance, abs(b) * 1e-8)


def swedish_number(x):
    if isinstance(x, (int, float)):
        return float(x)
    if not isinstance(x, str):
        return None
    try:
        return float(re.sub(r"[\s\u00a0\u202f]", "", x).replace("−", "-").replace(",", "."))
    except ValueError:
        return None


class Client:
    def __init__(self):
        self.lock = threading.Lock()
        self.requests = 0
        self.failures = 0
        self.started = time.monotonic()
        self.cache = {}
        self.cache_lock = threading.Lock()

    def request(self, path, payload=None):
        with self.lock:
            if self.failures >= 8 or self.requests >= 450 or time.monotonic() - self.started > 150:
                raise RuntimeError("Avanza-hämtningen avbröts")
            self.requests += 1
        headers = {"User-Agent": "Mozilla/5.0", "Accept": "application/json"}
        data = None
        if payload is not None:
            data = json.dumps(payload).encode("utf-8")
            headers["Content-Type"] = "application/json"
        try:
            req = urllib.request.Request("https://www.avanza.se" + path, data=data, headers=headers)
            with urllib.request.urlopen(req, timeout=10) as resp:
                result = json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code in (429, 403) or e.code >= 500:
                with self.lock:
                    self.failures += 1
            raise
        except Exception:
            with self.lock:
                self.failures += 1
            raise
        with self.lock:
            self.failures = 0
        return result

    def cached(self, path):
        with self.cache_lock:
            if path not in self.cache:
                self.cache[path] = [threading.Lock(), False, None]
            entry = self.cache[path]
        with entry[0]:
            if not entry[1]:
                entry[2] = self.request(path)
                entry[1] = True
            return entry[2]

    def search(self, query):
        hits = []
        start = 0
        for _ in range(5):
            res = self.request("/_api/search/filtered-search", {
                "query": query,
                "searchFilter": {"types": ["CERTIFICATE"]},
                "screenSize": "DESKTOP",
                "originPath": "/sok.html",
                "pagination": {"from": start, "size": 100},
            })
            page = res.get("hits") or []
            hits.extend(page)
            start += len(page)
            if not page or start >= (res.get("totalNumberOfHits") or 0):
                break
        return hits


def underlying_reference(chart, day):
    """Avanzas underliggande slutkurs hamtas fran slutet av dagen, normalt 22:50.
    Punkter fran 23:00 kan hora till en ny handelsperiod."""
    points = []
    for p in chart.get("ohlc") or []:
        if not p.get("timestamp") or not positive(p.get("close")):
            continue
        dt = when(p["timestamp"])
        if dt.date() == day:
            points.append((dt, p))
    points.sort(key=lambda x: x[0])
    before = [(dt, p) for dt, p in points if minutes(dt) < 23 * 60]
    if not before:
        return None, []
    last_dt, last = before[-1]
    values = [last["close"]]
    # Nar USA och Sverige har olika sommartid stanger USA-marknaden en timme tidigare.
    noon = datetime.datetime(day.year, day.month, day.day, 12, 0, tzinfo=TZ)
    offset = noon.utcoffset() - noon.astimezone(NY).utcoffset()
    if offset != datetime.timedelta(hours=6):
        earlier = [p for dt, p in before if minutes(dt) < 22 * 60]
        if earlier:
            values.append(earlier[-1]["close"])
    return last_dt, values


class AssetCollector:
    def __init__(self, client, key, now):
        self.client = client
        self.key = key
        self.name = NAMES[key]
        self.now = now
        self.today = now.date()
        self.unavailable = None
        self.errors = 0
        self.probe = None

    def pattern(self, direction):
        return re.compile(r"^" + direction.upper() + " " + self.name + r" X([0-9]+(?:[.,][0-9]+)?) AVA(?: [0-9]+)?$")

    def chart(self, kind, oid):
        return self.client.cached(f"/_api/price-chart/{kind}/{oid}?timePeriod=one_week")

    def underlying(self, d, ref_day=None):
        u = d.get("underlying") or {}
        uid = str(u.get("orderbookId") or "")
        uq = u.get("quote") or {}
        prev = u.get("previousClosingPrice")
        last = uq.get("last")
        if not uid.isdigit() or str(u.get("name", "")).upper() != self.name:
            return None
        if not positive(prev) or not positive(last) or not positive(uq.get("timeOfLast")):
            return None
        qt = when(uq["timeOfLast"])
        if qt > self.now + datetime.timedelta(minutes=5):
            return None
        # Kursen maste vara fran i dag, eller fran timmarna strax fore en morgonuppdatering.
        if qt.date() != self.today:
            morning = minutes(self.now) < 8 * 60 + 15
            if not (morning and self.now - qt <= datetime.timedelta(hours=9) and qt.date() < self.today):
                return None
        return dict(uid=uid, prev=prev, last=last, qt=qt)

    def certificate_reference(self, cid, d):
        hist = d.get("historicalClosingPrices") or {}
        close = (hist.get("marketMaker") or {}).get("oneDay")
        source = "marketMaker"
        if not positive(close):
            close = hist.get("oneDay")
            source = "oneDay"
        if not positive(close):
            return None

        chart = self.chart("marketmaker", cid)
        days = {}
        if source == "marketMaker":
            for p in chart.get("marketMaker") or []:
                if p.get("timestamp") and positive(p.get("buy")):
                    dt = when(p["timestamp"])
                    if dt.date() < self.today:
                        days.setdefault(dt.date(), []).append((dt, p["buy"]))
        else:
            for p in chart.get("ohlc") or []:
                if p.get("timestamp") and positive(p.get("close")):
                    dt = when(p["timestamp"])
                    if dt.date() < self.today:
                        days.setdefault(dt.date(), []).append((dt, p["close"]))
        if not days:
            return None
        day = max(days)
        closing = sorted(days[day])[-1][1]
        if not same(close, closing):
            return None
        return close, source, day, chart

    def quotes(self, d):
        q = d.get("quote") or {}
        mm = q.get("marketMakerQuote") or {}
        bid, ask = q.get("buy"), q.get("sell")
        if positive(ask):
            return bid if positive(bid) else None, ask
        # Fore oppningen kan dagens bud saknas helt. Anvand da senaste buden
        # bara om alla aktuella bud saknas.
        outside = minutes(self.now) < 8 * 60 + 15 or minutes(self.now) >= 22 * 60
        if outside and not positive(bid) and not positive(mm.get("currentBuyPrice")) and not positive(mm.get("currentSellPrice")):
            latest = mm.get("latestSellPrice")
            stamp = mm.get("latestBuyPriceUpdated") or mm.get("updated")
            if positive(latest) and positive(stamp):
                if self.now - when(stamp) <= datetime.timedelta(days=5):
                    b = mm.get("latestBuyPrice")
                    return (b if positive(b) else None), latest
        return None, None

    def evaluate(self, cid, direction, leverage):
        d = self.client.cached(f"/_api/market-guide/certificate/{cid}")
        name = d.get("name") or ""
        m = self.pattern(direction).fullmatch(name)
        if not m or d.get("tradable") != "BUYABLE_AND_SELLABLE":
            return None, False
        lev = (d.get("keyIndicators") or {}).get("leverage")
        if not isinstance(lev, (int, float)) or not math.isfinite(lev) or abs(abs(lev) - leverage) > 1e-6:
            return None, False
        bid, ask = self.quotes(d)
        if not positive(ask):
            return None, False
        spread = (ask - bid) / ((ask + bid) / 2) if positive(bid) and ask >= bid else None
        # Mycket stora skillnader mellan kop- och saljkurs tyder pa ett nastan utslaget certifikat.
        if spread is not None and spread > 0.30:
            return None, False

        self.probe = self.probe or cid
        u = self.underlying(d)
        if not u:
            self.mark_unavailable(d)
            return None, True
        ref = self.certificate_reference(cid, d)
        if not ref:
            return None, True
        close, source, day, _ = ref

        chart = self.chart("stock", u["uid"])
        ref_time, values = underlying_reference(chart, day)
        if ref_time is None:
            return None, True
        tolerance = 0.00501 if u["prev"] >= 1 else 0.00001
        if not any(same(u["prev"], v, tolerance) for v in values):
            return None, True

        # Om underliggande har en senare avslutad vardag kan dagarna skilja sig.
        for p in chart.get("ohlc") or []:
            if p.get("timestamp"):
                pd = when(p["timestamp"]).date()
                if day < pd < self.today and pd.weekday() < 5:
                    return None, True

        if u["qt"] < ref_time:
            return None, True

        item = dict(
            id=cid, name=name, direction=direction, leverage=abs(lev),
            currency=(d.get("listing") or {}).get("currency") or "SEK",
            prev_close=close, prev_source=source,
            reference_date=str(day),
            underlying_id=u["uid"],
            underlying_prev=u["prev"],
            underlying_reference_time=ref_time.isoformat(),
        )
        return estimate_item(item, u), True

    def mark_unavailable(self, d):
        u = d.get("underlying") or {}
        q = u.get("quote") or {}
        stamp = q.get("timeOfLast")
        if positive(stamp):
            self.unavailable = dict(reason="stale", underlying_time=when(stamp).strftime("%Y-%m-%d %H:%M"))
        else:
            self.unavailable = dict(reason="missing")

    def rank_search(self, h):
        p = h.get("price") or {}
        last = swedish_number(p.get("last")) or 0
        spread = swedish_number(p.get("spread"))
        offered = spread is not None and 0 <= spread <= 30
        tier = 0 if last >= 0.5 else (1 if last >= 0.1 else 2)
        return (
            0 if h.get("buyable", True) else 1,
            0 if offered else 1,
            tier,
            spread if spread is not None else 9999,
            -last,
        )

    def side(self, direction):
        groups = {}
        seen = set()
        for h in self.client.search(f"{direction.upper()} {self.name} AVA"):
            title = h.get("title") or ""
            m = self.pattern(direction).fullmatch(title)
            cid = str(h.get("orderBookId") or "")
            if not m or not cid.isdigit() or cid in seen or h.get("buyable") is False:
                continue
            seen.add(cid)
            lev = float(m.group(1).replace(",", "."))
            groups.setdefault(lev, []).append(h)

        has_search_spreads = any(
            swedish_number((h.get("price") or {}).get("spread")) is not None
            for hs in groups.values() for h in hs
        )

        def collect_level(lev):
            candidates = sorted(groups[lev], key=self.rank_search)
            if has_search_spreads:
                filtered = []
                for h in candidates:
                    spread = swedish_number((h.get("price") or {}).get("spread"))
                    if spread is not None and 0 <= spread <= 30:
                        filtered.append(h)
                candidates = filtered
            fallback = None
            for h in candidates:
                if self.unavailable:
                    break
                cid = str(h["orderBookId"])
                try:
                    item, found = self.evaluate(cid, direction, lev)
                except Exception as e:
                    self.errors += 1
                    print(f"Avanza {self.key} {cid}: {type(e).__name__}: {e}", file=sys.stderr)
                    continue
                if item:
                    if item["estimate"] < 0.1 and len(candidates) > 1:
                        if fallback is None:
                            fallback = item
                        continue
                    return item
            return fallback

        out = []
        descending = sorted(groups, reverse=True)
        for lev in [l for l in descending if l >= 8]:
            if self.unavailable:
                break
            item = collect_level(lev)
            if item:
                out.append(item)
        if not out and not self.unavailable:
            for lev in [l for l in descending if l < 8]:
                item = collect_level(lev)
                if item:
                    out.append(item)
                    break
                if self.unavailable:
                    break
        return out


def estimate_item(item, u):
    result = dict(item)
    close = item["prev_close"]
    sign = 1 if item["direction"] == "Bull" else -1
    move = u["last"] / u["prev"] - 1
    estimate = max(0.0, close * (1 + sign * item["leverage"] * move))
    if not math.isfinite(estimate):
        raise ValueError("ogiltig uppskattning")
    result["estimate"] = round(estimate, 4)
    result["change_pct"] = round((estimate / close - 1) * 100, 3)
    result["underlying_time"] = u["qt"].strftime("%Y-%m-%d %H:%M")
    return result


def public_result(now, items, unavailable=None):
    result = dict(date=str(now.date()), before_open=minutes(now) < 8 * 60 + 15, Bull=[], Bear=[])
    for direction in ("Bull", "Bear"):
        for item in items.get(direction) or []:
            result[direction].append({k: item[k] for k in (
                "id", "name", "direction", "leverage", "currency", "prev_close",
                "estimate", "change_pct", "reference_date", "underlying_time")})
    if unavailable:
        result["unavailable"] = unavailable
    return result


def collect(now, cache=None):
    """Returnerar sidans uppskattningar och dagens sparade certifikatlista."""
    client = Client()
    today = str(now.date())
    cache = cache or {}
    same_day = cache.get("date") == today
    old_assets = (cache.get("assets") or {}) if same_day else {}
    old_retries = (cache.get("retries") or {}) if same_day else {}
    fields = ("id", "name", "direction", "leverage", "currency", "prev_close",
              "estimate", "change_pct", "reference_date", "underlying_time")

    def has(items):
        return bool(items and (items.get("Bull") or items.get("Bear")))

    def clean(entry):
        items = {"Bull": [], "Bear": []}
        if not isinstance(entry, dict):
            return items
        for direction in ("Bull", "Bear"):
            for item in entry.get(direction) or []:
                try:
                    est = item["estimate"]
                    ok = (all(k in item for k in fields)
                          and positive(item["prev_close"]) and positive(item["underlying_prev"])
                          and positive(item["leverage"]) and item["direction"] == direction
                          and isinstance(est, (int, float)) and math.isfinite(est) and est >= 0
                          and str(item["id"]).isdigit() and str(item["underlying_id"]).isdigit())
                    datetime.datetime.fromisoformat(item["underlying_reference_time"])
                except (KeyError, TypeError, ValueError, AttributeError):
                    ok = False
                if ok:
                    items[direction].append(item)
        return items

    def due(retry):
        if not retry or not retry.get("last_attempt"):
            return True
        try:
            last = datetime.datetime.fromisoformat(retry["last_attempt"])
            elapsed = now.astimezone(datetime.timezone.utc) - last.astimezone(datetime.timezone.utc)
        except (TypeError, ValueError):
            return True
        return elapsed >= datetime.timedelta(hours=1) or elapsed < datetime.timedelta(0)

    def initial(collector, directions):
        items = {"Bull": [], "Bear": []}
        for direction in directions:
            if collector.unavailable:
                break
            try:
                items[direction] = collector.side(direction)
            except Exception as e:
                collector.errors += 1
                print(f"Avanza {collector.key} {direction}: {type(e).__name__}: {e}", file=sys.stderr)
        return clean(items)

    def one(key):
        cached = clean(old_assets.get(key))
        retry = old_retries.get(key)
        items = {"Bull": [], "Bear": []}
        unavailable = (retry or {}).get("unavailable")
        transient = False

        if has(cached):
            # Ett anrop per tillgang ger underliggande kurs och kontrollerar referenskursen.
            collector = AssetCollector(client, key, now)
            probe = (cached["Bull"] or cached["Bear"])[0]
            try:
                d = client.request(f"/_api/market-guide/certificate/{probe['id']}")
                u = collector.underlying(d)
                if not u:
                    collector.mark_unavailable(d)
                    unavailable = collector.unavailable
                    transient = True
                else:
                    hist = d.get("historicalClosingPrices") or {}
                    current_close = (hist.get("marketMaker") or {}).get("oneDay")
                    if not positive(current_close):
                        current_close = hist.get("oneDay")
                    for direction in ("Bull", "Bear"):
                        for item in cached[direction]:
                            if u["uid"] != item["underlying_id"] or not same(u["prev"], item["underlying_prev"]):
                                continue
                            if not same(current_close, probe["prev_close"]):
                                continue
                            if u["qt"] < datetime.datetime.fromisoformat(item["underlying_reference_time"]):
                                continue
                            items[direction].append(estimate_item(item, u))
                    # Behall endast referenser som fortfarande gar att anvanda.
                    cached = clean(items)
                    unavailable = None if has(items) else dict(reason="reference")
            except Exception as e:
                print(f"Avanza {key}: {type(e).__name__}: {e}", file=sys.stderr)
                transient = True
                unavailable = dict(reason="missing")

        missing = [direction for direction in ("Bull", "Bear") if not cached[direction]]
        # En tillfalligt gammal underliggande kurs stoppar inte anvandningen av
        # tidigare sparade referenser vid nasta uppdatering.
        should_fetch = bool(missing) and due(retry)
        if transient and not due(retry):
            should_fetch = False

        if should_fetch:
            collector = AssetCollector(client, key, now)
            directions = tuple(missing) if has(items) else ("Bull", "Bear")
            fresh = initial(collector, directions)
            for direction in ("Bull", "Bear"):
                if fresh[direction]:
                    items[direction] = fresh[direction]
                    cached[direction] = fresh[direction]
            retry = dict(
                last_attempt=now.isoformat(),
                unavailable=collector.unavailable or (None if has(items) else dict(reason="missing")),
            )
            if has(items):
                unavailable = None
            else:
                unavailable = retry["unavailable"]
            if cached["Bull"] and cached["Bear"]:
                retry = None
            elif has(cached):
                retry["unavailable"] = None

        if has(items):
            unavailable = None
        elif not unavailable:
            unavailable = dict(reason="missing")
        saved = None
        if has(cached):
            saved = dict(Bull=cached["Bull"], Bear=cached["Bear"],
                         probe=(cached["Bull"] or cached["Bear"])[0]["id"], unavailable=None)
        return key, saved, retry, public_result(now, items, unavailable)

    results = {}
    new_cache = dict(date=today, assets={}, retries={})
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(one, key): key for key in NAMES}
        for future in concurrent.futures.as_completed(futures):
            key = futures[future]
            try:
                key, saved, retry, result = future.result()
            except Exception as e:
                print(f"Avanza {key}: {type(e).__name__}: {e}", file=sys.stderr)
                saved = None
                retry = dict(last_attempt=now.isoformat(), unavailable=dict(reason="missing"))
                result = public_result(now, {}, retry["unavailable"])
            if saved is not None:
                new_cache["assets"][key] = saved
            if retry is not None:
                new_cache["retries"][key] = retry
            results[key] = result
    new_cache["assets"] = dict(sorted(new_cache["assets"].items()))
    new_cache["retries"] = dict(sorted(new_cache["retries"].items()))
    print(f"Avanza: {client.requests} anrop")
    return results, new_cache
