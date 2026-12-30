/* Kursstatistik: läser data/stats.json och visar statistiken. Ingen data skickas någonstans. */
(function () {
  "use strict";
  var ORDER = ["gold", "oil", "copper", "silver", "omx", "nvidia"];
  var RULE_ORDER = ["week_trend", "prev_day", "gap", "first_hour", "morning", "orb", "pre_us", "clear_trend"];
  var VERDICT = { battre: "oftare än slumpen i test", osaker: "inte säkert bättre än slumpen", slump: "inte bättre än slumpen", for_fa: "för få testdagar" };
  var DATA = null;
  var SEL = null;
  try { SEL = localStorage.getItem("kursstatistik_vald"); } catch (e) { SEL = null; }
  try { var q = new URLSearchParams(location.search).get("tillgang"); if (q) SEL = q; } catch (e) {}

  function $(id) { return document.getElementById(id); }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]; }); }
  function num(x, d) {
    if (x == null || isNaN(x)) return "-";
    return Number(x).toLocaleString("sv-SE", { minimumFractionDigits: d == null ? 2 : d, maximumFractionDigits: d == null ? 2 : d });
  }
  function pct(x, d) { if (x == null || isNaN(x)) return "-"; return (x > 0 ? "+" : "") + num(x, d == null ? 2 : d) + " %"; }
  function share(x) { if (x == null || isNaN(x)) return "-"; return num(x * 100, 0) + " %"; }
  function dirWord(d) { return d > 0 ? "upp" : d < 0 ? "ner" : "oförändrad"; }
  function dirCls(d) { return d > 0 ? "up" : d < 0 ? "down" : ""; }
  function kn(k, n) { return n ? k + " av " + n : "inga dagar"; }
  function price(x) { if (x == null) return "-"; return num(x, x >= 1000 ? 1 : 2); }

  function load() {
    fetch("data/stats.json", { cache: "no-store" }).then(function (r) {
      if (!r.ok) throw new Error("HTTP " + r.status);
      return r.json();
    }).then(function (d) {
      DATA = d;
      if (!SEL || !d.assets[SEL]) SEL = ORDER.filter(function (k) { return d.assets[k]; })[0];
      renderHeader();
      renderPicker();
      renderAll();
    }).catch(function (err) {
      $("updated").textContent = "Kunde inte läsa statistiken (" + err.message + "). Om du öppnat filen direkt från mobilen, öppna den i stället via webbadressen på GitHub Pages.";
    });
  }

  function renderHeader() {
    var st = DATA.status || {};
    $("updated").textContent = "Senast beräknad: " + (DATA.generated || "-") + " svensk tid." + (st.last_success ? " Senaste lyckade hämtning: " + st.last_success + "." : "");
    var fails = [];
    var assets = st.assets || {};
    Object.keys(assets).forEach(function (k) {
      if (assets[k].ok === false) {
        var nm = DATA.assets[k] ? DATA.assets[k].name : k;
        fails.push(nm + ": hämtningen misslyckades " + (assets[k].last_error_at || "") + ". Visar senast sparade data" + (assets[k].last_success ? " från " + assets[k].last_success : "") + ".");
      }
    });
    var el = $("status");
    if (fails.length) { el.hidden = false; el.textContent = fails.join(" "); } else { el.hidden = true; }
  }

  function renderPicker() {
    var nav = $("picker");
    nav.innerHTML = "";
    ORDER.forEach(function (k) {
      if (!DATA.assets[k]) return;
      var b = document.createElement("button");
      b.type = "button";
      b.textContent = DATA.assets[k].name;
      b.setAttribute("aria-pressed", k === SEL ? "true" : "false");
      b.onclick = function () {
        SEL = k;
        try { localStorage.setItem("kursstatistik_vald", k); } catch (e) {}
        renderPicker(); renderAll();
        $("copyMsg").textContent = "";
      };
      nav.appendChild(b);
    });
  }

  function renderAll() {
    var a = DATA.assets[SEL];
    if (!a) return;
    renderToday(a);
    renderSignals(a);
    renderSlots(a);
    renderPreUs(a);
    renderTrends(a);
    renderRules(a);
    renderPooled();
    renderLog(a);
  }

  function openingGapText(c) {
    var g = c.opening_gap;
    if (!g || g.gap_pct == null) return "";
    function amount(v) {
      v = Math.abs(v);
      return num(v, v > 0 && v < 0.005 ? 3 : 2) + " %";
    }
    var subject = g.mode === "premarket"
      ? "Förhandel, senaste kursen (kl " + g.time + ", " + price(g.price) + ")"
      : "Dagens öppningskurs (kl " + g.time + ", " + price(g.price) + ")";
    var previous = "stängningen föregående hela handelsdag (" + g.prev_date + ", " + price(g.prev_close) + ")";
    var text;
    if (g.gap_pct === 0) {
      text = subject + " är oförändrad (0,00 %) jämfört med " + previous + ".";
    } else {
      var change = amount(g.gap_pct);
      if (Math.abs(g.gap_pct) < 0.0005) change = "mindre än 0,001 %";
      text = subject + " ligger " + change + (g.gap_pct > 0 ? " över " : " under ") + previous + ".";
    }
    if (g.median_abs_pct != null) {
      text += g.unusual ? " Det är ett ovanligt stort hopp." : " Det är inte ett ovanligt stort hopp.";
      text += " Typiskt hopp vid öppningen tidigare dagar: " + amount(g.median_abs_pct) + " (median upp eller ner, " + g.n + " hela handelsdagar).";
      text += " Ett hopp räknas som ovanligt stort om det är minst lika stort som medianen.";
    } else {
      text += " Det finns inte tillräckligt med tidigare dagar för att avgöra om hoppet är ovanligt stort.";
    }
    return text + " Detta är bara en beskrivning, inte en köp- eller säljsignal.";
  }

  function certKey(direction) { return "kursstatistik_cert_" + SEL + "_" + direction; }
  function certStored(direction) {
    try { return localStorage.getItem(certKey(direction)); } catch (e) { return null; }
  }
  function certPrice(x, currency) {
    if (x == null || isNaN(x)) return "-";
    var d = Math.abs(x) < 0.1 ? 4 : (Math.abs(x) < 10 ? 3 : 2);
    return num(x, d) + " " + (currency === "SEK" || !currency ? "kr" : currency);
  }
  function certLev(x) {
    return "X" + Number(x).toLocaleString("sv-SE", { maximumFractionDigits: 2 });
  }
  function certData(a) {
    var d = a.certificates;
    if (!d) {
      var hasCertificates = ["Guld", "Olja", "Koppar", "Silver"].indexOf(a.name) >= 0;
      if (!hasCertificates) return null;
      var currentDay = new Date().toLocaleDateString("sv-SE", { timeZone: "Europe/Stockholm" });
      return { date: currentDay, Bull: [], Bear: [], unavailable: { reason: "missing" } };
    }
    try {
      var today = new Date().toLocaleDateString("sv-SE", { timeZone: "Europe/Stockholm" });
      if (d.date !== today) return { date: d.date, Bull: [], Bear: [], unavailable: { reason: "old" } };
    } catch (e) {}
    return d;
  }
  function certSelection(d, direction) {
    var list = (d[direction] || []).slice().sort(function (x, y) { return y.leverage - x.leverage; });
    if (!list.length) return null;
    var high = list.filter(function (x) { return x.leverage > 10; });
    var def = high.length ? high[0] : list[0];
    var stored = certStored(direction);
    var chosen = stored ? list.filter(function (x) { return String(x.id) === String(stored); })[0] : null;
    return { list: list, selected: chosen || def, explicit: !!chosen, missing: !!stored && !chosen };
  }
  function certLine(x) {
    return x.name + " (hävstång " + certLev(x.leverage) + "): stängningskurs " + x.reference_date + " " +
      certPrice(x.prev_close, x.currency) + ", uppskattat pris " + certPrice(x.estimate, x.currency) +
      " (" + pct(x.change_pct) + "). Underliggande kurs " + x.underlying_time + " svensk tid.";
  }
  function certHeading(d) {
    return d.before_open ? "Uppskattning av certifikatens startkurs kl 08:15" : "Uppskattning av certifikatens nuvarande värde";
  }
  function certUnavailable(a, d) {
    var u = d.unavailable || {};
    var text = "Uppskattningen för " + a.name.toLowerCase() + " är inte tillgänglig.";
    if (u.reason === "stale" && u.underlying_time) {
      text += " Avanzas senaste kurs för den underliggande marknaden är från " + u.underlying_time + " och är för gammal.";
    } else if (u.reason === "old") {
      text += " Sidans uppgifter är inte från i dag.";
    } else if (u.reason === "reference") {
      text += " Avanzas stängningskurser kunde inte kopplas till samma tidigare handelsdag.";
    } else {
      text += " Inga uppskattade priser kunde inte räknas fram just nu.";
    }
    text += " Sidan försöker automatiskt hämta nya uppgifter från Avanza, högst en gång i timmen.";
    return text;
  }
  function certHtml(a) {
    var d = certData(a);
    if (!d) return "";
    if (!(d.Bull || []).length && !(d.Bear || []).length) {
      return '<p class="muted small">' + esc(certUnavailable(a, d)) + "</p>";
    }
    var h = ['<div class="certificates"><h3>' + esc(certHeading(d)) + "</h3>"];
    ["Bull", "Bear"].forEach(function (direction) {
      var sel = certSelection(d, direction);
      h.push('<div class="cert-side"><label for="cert-' + direction + '">' + direction + "</label>");
      if (!sel) {
        h.push('<p class="muted small">Ingen uppskattning tillgänglig för ' + direction + ".</p></div>");
        return;
      }
      h.push('<select id="cert-' + direction + '"><option value="">Automatiskt val (högsta tillgängliga hävstång)</option>');
      sel.list.forEach(function (x) {
        h.push('<option value="' + esc(x.id) + '"' + (sel.explicit && String(sel.selected.id) === String(x.id) ? " selected" : "") + ">" +
          esc(x.name + " (hävstång " + certLev(x.leverage) + ")") + "</option>");
      });
      h.push("</select>");
      if (sel.missing) h.push('<p class="muted small">Ditt tidigare valda certifikat finns inte med nu. Visar automatiskt val.</p>');
      h.push("<p>" + esc(certLine(sel.selected)) + "</p></div>");
    });
    h.push('<p class="muted small">Detta är en uppskattning från Avanzas kurser, utan hänsyn till skillnaden mellan köp- och säljkurs. Det verkliga priset kan skilja sig. Ingen köp- eller säljsignal.</p></div>');
    return h.join("");
  }
  function bindCerts(a) {
    ["Bull", "Bear"].forEach(function (direction) {
      var el = $("cert-" + direction);
      if (!el || !el.addEventListener) return;
      el.addEventListener("change", function () {
        try {
          if (el.value) localStorage.setItem(certKey(direction), el.value);
          else localStorage.removeItem(certKey(direction));
        } catch (e) {}
        renderToday(a);
        copyMsgClear();
        var again = $("cert-" + direction);
        if (again && again.focus) again.focus();
      });
    });
  }
  function copyMsgClear() {
    var el = $("copyMsg");
    if (el) el.textContent = "";
  }
  function certCopy(a) {
    var d = certData(a);
    if (!d) return [];
    if (!(d.Bull || []).length && !(d.Bear || []).length) return [certUnavailable(a, d)];
    var out = [certHeading(d) + " (ingen köp- eller säljsignal):"];
    ["Bull", "Bear"].forEach(function (direction) {
      var sel = certSelection(d, direction);
      if (!sel) {
        out.push(direction + ": ingen uppskattning tillgänglig.");
      } else if (sel.explicit) {
        out.push(certLine(sel.selected));
      } else {
        var high = sel.list.filter(function (x) { return x.leverage > 10; });
        if (high.length) {
          high.forEach(function (x) { out.push(certLine(x)); });
        } else {
          out.push(direction + ": inget tillgängligt certifikat över X10.");
          out.push(certLine(sel.selected));
        }
      }
    });
    return out;
  }

  function renderToday(a) {
    var c = a.current || {};
    var h = [];
    h.push('<p class="muted small">' + esc(a.name) + " (" + esc(a.symbol) + "), " + a.n_days + " hela handelsdagar från " + esc(a.first_day) + " till " + esc(a.last_day) + ". Handelsfönster " + esc(a.window.start) + " till " + esc(a.window.end) + ". USA-börsen öppnar " + esc(a.us_open_today) + " i dag.</p>");
    var gapText = openingGapText(c);
    if (gapText) {
      var splitAt = gapText.indexOf(" Typiskt hopp");
      if (splitAt < 0) h.push('<p><strong>' + esc(gapText) + '</strong></p>');
      else h.push('<p><strong>' + esc(gapText.slice(0, splitAt)) + '</strong>' + esc(gapText.slice(splitAt)) + '</p>');
    }
    h.push('<div class="kv">');
    if (c.week) h.push("<div>Veckotrend: stängning " + esc(c.week.from_date) + " till " + esc(c.week.to_date) + '</div><div class="' + dirCls(c.week.dir) + '">' + pct(c.week.pct) + "</div>");
    if (c.week_next) h.push("<div>Veckotrend inför nästa handelsdag (" + esc(c.week_next.from_date) + " till " + esc(c.week_next.to_date) + ')</div><div class="' + dirCls(c.week_next.dir) + '">' + pct(c.week_next.pct) + "</div>");
    if (c.prev) h.push("<div>Föregående hela dag " + esc(c.prev.date) + '</div><div class="' + dirCls(c.prev.dir) + '">' + pct(c.prev.pct) + "</div>");
    var t = c.today;
    if (t) {
      h.push("<div>I dag öppning " + esc(t.start) + "</div><div>" + price(t.open) + "</div>");
      h.push("<div>Senast " + esc(t.last_time) + (t.complete ? " (dagen slut)" : "") + '</div><div class="' + dirCls(t.pct) + '">' + price(t.last) + " (" + pct(t.pct) + ")</div>");
      h.push("<div>Högst / lägst i dag</div><div>" + price(t.high) + " / " + price(t.low) + "</div>");
      if (t.pre_us_pct != null) {
        h.push("<div>" + (a.kind === "us" ? "Förhandeln fram till öppning " : "Från dagens start till USA-öppningen ") + esc(t.us_open) + '</div><div class="' + dirCls(t.pre_us_pct) + '">' + pct(t.pre_us_pct) + "</div>");
        h.push('<div>Från USA-öppningen till senast</div><div class="' + dirCls(t.since_us_open_pct) + '">' + pct(t.since_us_open_pct) + "</div>");
      }
    } else if (c.before_open && c.pre_us_so_far) {
      h.push("<div>Förhandeln " + esc(c.pre_us_so_far.start) + " till senast, före öppning " + esc(c.pre_us_so_far.until) + '</div><div class="' + dirCls(c.pre_us_so_far.pct) + '">' + pct(c.pre_us_so_far.pct) + "</div>");
    } else {
      h.push("<div>I dag</div><div>ingen handel registrerad ännu</div>");
    }
    if (c.pre_us_so_far && t) h.push("<div>Hittills före USA-öppningen " + esc(c.pre_us_so_far.until) + '</div><div class="' + dirCls(c.pre_us_so_far.pct) + '">' + pct(c.pre_us_so_far.pct) + "</div>");
    h.push("</div>");
    var certs = certHtml(a);
    if (certs) h.push(certs);
    if (a.baseline) h.push('<p class="muted small">Andel dagar som stängde över öppningen i fönstret: ' + kn(a.baseline.up, a.baseline.n) + " (" + share(a.baseline.share_up) + ").</p>");
    $("today").innerHTML = h.join("");
    bindCerts(a);
  }

  function ruleTag(e) {
    if (!e) return "";
    return '<span class="tag ' + esc(e.verdict) + '">' + esc(VERDICT[e.verdict] || e.verdict) + "</span>";
  }

  function signalState(a, rid) {
    var c = a.current || {};
    var s = (c.signals || {})[rid];
    var t = c.today;
    if (!s) {
      if (rid === "clear_trend" && c.signals && c.signals.pre_us) return { text: "ingen tydlig trend (rörelsen var mindre än " + num(a.clear_threshold_pct, 2) + " %)", dir: 0 };
      if (rid === "orb" ) return { text: t ? "inget utbrott ännu eller inte känt" : "inte känt ännu", dir: 0 };
      return { text: "inte känt ännu", dir: 0 };
    }
    if (s.no_break) return { text: "inget utbrott ur öppningsintervallet", dir: 0 };
    var txt = "pekar " + dirWord(s.pred) + (s.known_at ? " (känd " + s.known_at + ")" : "");
    if (s.outcome) txt += ". Utfall: " + (s.outcome === s.pred ? "rätt" : "fel");
    else if (t && t.complete) txt += ". Utfall: oavgjort";
    else txt += ". Utfall: inte klart";
    return { text: txt, dir: s.pred, outcome: s.outcome };
  }

  function renderSignals(a) {
    var h = [];
    RULE_ORDER.forEach(function (rid) {
      var e = a.rules[rid];
      if (!e) return;
      var st = signalState(a, rid);
      h.push('<div class="sig"><div class="name">' + esc(e.name) + ruleTag(e) + '</div>');
      h.push('<div class="' + dirCls(st.dir) + '">' + esc(st.text) + "</div>");
      h.push('<div class="muted small">Test: ' + kn(e.test.hits, e.test.n) + (e.test.hit != null ? " (" + share(e.test.hit) + ")" : "") + ". Alla dagar: " + kn(e.all.hits, e.all.n) + ". " + esc(e.when) + "</div></div>");
    });
    if (!(a.current && (a.current.today || a.current.signals))) h.unshift('<p class="muted">Inga signaler för i dag ännu.</p>');
    $("signals").innerHTML = h.join("");
  }

  function renderSlots(a) {
    var max = 0;
    a.profile.forEach(function (p) { if (p.avg_abs > max) max = p.avg_abs; });
    var h = ["<thead><tr><th>Tid</th><th>Rörelse %</th><th>Upp / ner</th><th>Med tecken</th><th>Topp / botten</th></tr></thead><tbody>"];
    a.profile.forEach(function (p) {
      var w = max ? Math.round(60 * p.avg_abs / max) : 0;
      h.push("<tr><td>" + esc(p.slot) + (p.premarket ? ' <span class="tag">före 15:30</span>' : "") + '</td><td>' + num(p.avg_abs, 2) + "</td><td>" + share(p.share_up) + " / " + share(p.share_down) + '</td><td class="' + dirCls(p.avg_signed) + '">' + pct(p.avg_signed, 3) + "</td><td>" + share(p.share_high) + " / " + share(p.share_low) + "</td></tr>");
    });
    h.push("</tbody>");
    $("slots").innerHTML = h.join("");
  }

  function preBlock(b, label) {
    if (!b || !b.n) return "<p>" + esc(label) + ": inga dagar.</p>";
    var h = "<p><strong>" + esc(label) + "</strong> (" + b.n + " dagar)<br>";
    h += "När det gick upp före USA-öppningen fortsatte det upp efteråt " + kn(b.pre_up_then_up.k, b.pre_up_then_up.n) + " gånger.<br>";
    h += "När det gick ner före USA-öppningen fortsatte det ner efteråt " + kn(b.pre_down_then_down.k, b.pre_down_then_down.n) + " gånger.<br>";
    h += "Samma riktning totalt: " + kn(b.continued.k, b.continued.n) + " (" + share(b.continued.share) + ").<br>";
    h += "Snitt efter öppningen när det gått upp före: " + pct(b.avg_post_after_up) + ", när det gått ner före: " + pct(b.avg_post_after_down) + ".<br>";
    h += "Samband (korrelation) mellan rörelsen före och efter: " + num(b.corr, 2) + ".</p>";
    return h;
  }

  function renderPreUs(a) {
    var p = a.pre_us;
    var h = [];
    h.push('<p class="muted small">Rörelsen från ' + esc(p.from_label) + " fram till USA-börsens öppning jämförs med riktningen från öppningen till slutet av handelsfönstret." + (a.kind === "omx" ? " OMXS30 stänger 17:30, så tiden efter öppningen är kort." : "") + "</p>");
    h.push(preBlock(p.all, "Alla dagar"));
    h.push(preBlock(p.test, "Testdelen"));
    var e = a.rules.pre_us;
    if (e) h.push("<p>Bedömning: " + ruleTag(e) + " " + esc(e.verdict_text) + "</p>");
    $("preus").innerHTML = h.join("");
  }

  function cont(c) {
    if (!c || !c.n) return "inga dagar";
    return "fortsatte " + c.continued + ", vände " + c.reversed + " av " + c.n + " (" + share(c.share_continued) + " fortsatte)";
  }

  function renderTrends(a) {
    var h = [];
    h.push('<p class="muted small">En tydlig trend betyder att rörelsen från dagens start fram till kontrollpunkten var minst så stor som medianen för den rörelsen. Medianen är räknad på träningsdelen.</p>');
    (a.trends || []).forEach(function (t) {
      h.push("<h3>Vid " + esc(t.label) + "</h3>");
      h.push("<p>Gräns för tydlig trend: " + num(t.threshold_pct, 2) + " %.</p><ul>");
      h.push("<li>Tydlig trend, alla dagar: " + cont(t.all.clear) + "</li>");
      h.push("<li>Tydlig uppgång: " + cont(t.all.clear_up) + "</li>");
      h.push("<li>Tydlig nedgång: " + cont(t.all.clear_down) + "</li>");
      h.push("<li>Mindre rörelse än gränsen: " + cont(t.all.weak) + "</li>");
      h.push("<li>Tydlig trend, testdelen: " + cont(t.test.clear) + "</li>");
      h.push("</ul>");
    });
    var td = a.trend_days;
    if (td) {
      h.push("<h3>Trenddagar i efterhand</h3><p>" + esc(td.desc) + "</p><p>Uppåt: " + td.up + " dagar. Nedåt: " + td.down + " dagar. Av " + td.n + " dagar (" + share(td.share) + "). Gräns: " + num(td.threshold_pct, 2) + " %.</p>");
    }
    $("trends").innerHTML = h.join("");
  }

  function ci(c) { return c && c[0] != null ? num(c[0] * 100, 0) + " till " + num(c[1] * 100, 0) + " %" : "-"; }

  function renderRules(a) {
    var h = [];
    h.push('<p class="muted small">Träningsdel: ' + esc(a.train.first) + " till " + esc(a.train.last) + " (" + a.train.n + " dagar). Testdel: " + esc(a.test.first) + " till " + esc(a.test.last) + " (" + a.test.n + " dagar)." + (a.excluded && a.excluded.length ? " Ej medräknade dagar: " + a.excluded.map(esc).join(", ") + "." : "") + "</p>");
    RULE_ORDER.forEach(function (rid) {
      var e = a.rules[rid];
      if (!e) return;
      h.push('<div class="rule"><div class="name"><strong>' + esc(e.name) + "</strong>" + ruleTag(e) + "</div>");
      h.push('<div class="muted small">' + esc(e.desc) + "</div>");
      h.push("<div>Träning: " + kn(e.train.hits, e.train.n) + ". Test: " + kn(e.test.hits, e.test.n) + (e.test.hit != null ? " (" + share(e.test.hit) + ", osäkerhetsintervall " + ci(e.test.ci) + ")" : "") + ".</div>");
      if (e.test.baseline_majority != null) h.push('<div class="muted small">Att alltid välja den vanligaste riktningen efter signalen hade gett ' + share(e.test.baseline_majority) + " i testdelen.</div>");
      if (e.mode === -1 && e.test_opposite) h.push('<div class="muted small">Regeln träffade under 50 procent i träningsdelen. Tvärtom i testdelen: ' + kn(e.test_opposite.hits, e.test_opposite.n) + ".</div>");
      h.push('<div class="small">' + esc(e.verdict_text) + "</div></div>");
    });
    $("rules").innerHTML = h.join("");
  }

  function renderPooled() {
    var h = ['<div class="tablewrap"><table><thead><tr><th>Regel</th><th>Test</th><th>Andel</th><th>Bedömning</th></tr></thead><tbody>'];
    RULE_ORDER.forEach(function (rid) {
      var p = DATA.pooled[rid];
      if (!p) return;
      h.push("<tr><td>" + esc(p.name) + "</td><td>" + kn(p.test_hits, p.test_n) + "</td><td>" + share(p.test_hit) + "</td><td>" + esc(VERDICT[p.verdict] || "") + "</td></tr>");
    });
    h.push("</tbody></table></div>");
    h.push('<p class="muted small">Dagar för olika tillgångar hänger ihop, så det sammanslagna antalet överskattar hur mycket information som finns. ' + DATA.n_tests + " regler testas samtidigt, så någon enstaka regel kan se bra ut av slump.</p>");
    $("pooled").innerHTML = h.join("");
  }

  function renderLog(a) {
    var L = DATA.signal_log || {};
    var sum = (L.summary || {})[SEL] || {};
    var h = ['<div class="tablewrap"><table><thead><tr><th>Regel</th><th>Rätt</th><th>Fel</th><th>Andel rätt</th><th>Live rätt/fel</th><th>Väntar</th></tr></thead><tbody>'];
    RULE_ORDER.forEach(function (rid) {
      var s = sum[rid];
      if (!s) return;
      var al = s.alla || {}, li = s.live || {};
      h.push("<tr><td>" + esc(a.rules[rid] ? a.rules[rid].name : rid) + "</td><td>" + al.right + "</td><td>" + al.wrong + "</td><td>" + share(al.hit) + "</td><td>" + (li.right || 0) + "/" + (li.wrong || 0) + "</td><td>" + (al.pending || 0) + "</td></tr>");
    });
    h.push("</tbody></table></div>");
    if (L.started) h.push('<p class="muted small">Loggen startade ' + esc(L.started) + ". Totalt " + L.total + " poster för alla tillgångar.</p>");
    $("logsum").innerHTML = h.join("");
    var rows = (L.entries || []).filter(function (e) { return e.asset === SEL; }).slice(-80).reverse();
    var t = ['<thead><tr><th>Datum</th><th>Regel</th><th>Signal</th><th>Resultat</th><th>Källa</th></tr></thead><tbody>'];
    rows.forEach(function (e) {
      var res = e.result === "ratt" ? "rätt" : e.result === "fel" ? "fel" : e.result === "oavgjort" ? "oavgjort" : e.result === "ej_bedomd" ? "ej bedömd" : "väntar";
      t.push("<tr><td>" + esc(e.date) + "</td><td>" + esc(a.rules[e.rule] ? a.rules[e.rule].name : e.rule) + '</td><td class="' + dirCls(e.pred) + '">' + dirWord(e.pred) + "</td><td>" + res + "</td><td>" + esc(e.source) + "</td></tr>");
    });
    t.push("</tbody>");
    $("logentries").innerHTML = t.join("");
  }

  /* ---------------- text till AI ---------------- */
  function buildText() {
    var a = DATA.assets[SEL];
    var L = [];
    L.push("Jag bifogar en eller flera skärmdumpar från min handelsplattform (Avanza, hävstångscertifikat bull/bear).");
    L.push("Jämför skärmdumpen med statistiken nedan för " + a.name + ". Beskriv vad som syns i skärmdumpen och hur det förhåller sig till statistiken.");
    L.push("Var ärlig med osäkerheten. Statistiken visar vad som hänt tidigare, inte vad som kommer att hända. Om en regel inte varit bättre än slumpen, säg det. Ge inga säkra förutsägelser och säg tydligt om underlaget är för litet.");
    L.push("Detta är statistik, inte rådgivning.");
    L.push("");
    L.push("Statistik beräknad " + DATA.generated + " svensk tid. Tillgång: " + a.name + " (" + a.symbol + ").");
    L.push("Hela handelsdagar: " + a.n_days + " (" + a.first_day + " till " + a.last_day + "). Handelsfönster " + a.window.start + " till " + a.window.end + " svensk tid. USA-börsen öppnar " + a.us_open_today + " i dag.");
    var c = a.current || {};
    L.push("");
    L.push("LÄGET");
    if (c.week) L.push("Veckotrend " + c.week.from_date + " till " + c.week.to_date + ": " + pct(c.week.pct));
    if (c.week_next) L.push("Veckotrend inför nästa handelsdag: " + pct(c.week_next.pct));
    if (c.prev) L.push("Föregående hela dag " + c.prev.date + ": " + pct(c.prev.pct));
    var gapText = openingGapText(c);
    if (gapText) L.push(gapText);
    var t = c.today;
    if (t) {
      L.push("I dag: öppning " + price(t.open) + ", senast " + price(t.last) + " kl " + t.last_time + " (" + pct(t.pct) + "), högst " + price(t.high) + ", lägst " + price(t.low) + (t.complete ? ", dagen är slut" : ""));
      if (t.pre_us_pct != null) L.push("Före USA-öppningen: " + pct(t.pre_us_pct) + ". Från USA-öppningen till senast: " + pct(t.since_us_open_pct));
    } else if (c.pre_us_so_far) {
      L.push("Före öppningen, hittills: " + pct(c.pre_us_so_far.pct));
    }
    if (c.pre_us_so_far && t) L.push("Hittills före USA-öppningen: " + pct(c.pre_us_so_far.pct));
    certCopy(a).forEach(function (line) { L.push(line); });
    L.push("");
    L.push("DAGENS SIGNALER");
    RULE_ORDER.forEach(function (rid) {
      var e = a.rules[rid];
      if (!e) return;
      var st = signalState(a, rid);
      L.push("- " + e.name + ": " + st.text + ". Test: " + kn(e.test.hits, e.test.n) + ". Bedömning: " + (VERDICT[e.verdict] || "") + ".");
    });
    L.push("");
    L.push("HALVTIMMAR (tid, snitt rörelse %, andel upp, andel ner, snitt med tecken %, andel av dagar då dagens topp / botten kom då)");
    a.profile.forEach(function (p) {
      L.push(p.slot + (p.premarket ? " (före 15:30)" : "") + ": " + num(p.avg_abs, 2) + " %, upp " + share(p.share_up) + ", ner " + share(p.share_down) + ", " + pct(p.avg_signed, 3) + ", topp " + share(p.share_high) + ", botten " + share(p.share_low) + ", " + p.n + " dagar");
    });
    L.push("");
    L.push("FÖRE USA-BÖRSENS ÖPPNING");
    [["Alla dagar", a.pre_us.all], ["Testdelen", a.pre_us.test]].forEach(function (z) {
      var b = z[1];
      if (!b || !b.n) { L.push(z[0] + ": inga dagar."); return; }
      L.push(z[0] + " (" + b.n + "): upp före och upp efter " + kn(b.pre_up_then_up.k, b.pre_up_then_up.n) + ", ner före och ner efter " + kn(b.pre_down_then_down.k, b.pre_down_then_down.n) + ", samma riktning " + share(b.continued.share) + ", korrelation " + num(b.corr, 2));
    });
    L.push("");
    L.push("TRENDER UNDER DAGEN");
    (a.trends || []).forEach(function (tr) {
      L.push("Vid " + tr.label + " (gräns " + num(tr.threshold_pct, 2) + " %): tydlig trend " + cont(tr.all.clear) + "; tydlig uppgång " + cont(tr.all.clear_up) + "; tydlig nedgång " + cont(tr.all.clear_down) + "; testdelen " + cont(tr.test.clear));
    });
    if (a.trend_days) L.push("Trenddagar i efterhand: upp " + a.trend_days.up + ", ner " + a.trend_days.down + " av " + a.trend_days.n + ".");
    L.push("");
    L.push("REGLER, TRÄNING OCH TEST");
    L.push("Träningsdel " + a.train.first + " till " + a.train.last + ", testdel " + a.test.first + " till " + a.test.last + ".");
    RULE_ORDER.forEach(function (rid) {
      var e = a.rules[rid];
      if (!e) return;
      L.push("- " + e.name + ": träning " + kn(e.train.hits, e.train.n) + ", test " + kn(e.test.hits, e.test.n) + ". " + e.verdict_text);
    });
    var sum = ((DATA.signal_log || {}).summary || {})[SEL] || {};
    L.push("");
    L.push("SIGNALLOGG (rätt/fel, andel rätt, varav live)");
    RULE_ORDER.forEach(function (rid) {
      var s = sum[rid];
      if (!s || !a.rules[rid]) return;
      var al = s.alla || {}, li = s.live || {};
      L.push("- " + a.rules[rid].name + ": " + al.right + "/" + al.wrong + ", " + share(al.hit) + ", live " + (li.right || 0) + "/" + (li.wrong || 0) + ", väntar " + (al.pending || 0));
    });
    L.push("");
    L.push("Fråga till dig: Vad ser du i skärmdumpen, och stämmer det med statistiken ovan? Vilka slutsatser går att dra och vilka går inte att dra?");
    return L.join("\n");
  }

  function copyText() {
    if (!DATA) return;
    var txt = buildText();
    function ok() { $("copyMsg").textContent = "Kopierat. Klistra in i AI-tjänsten och bifoga din skärmdump."; }
    function fallback() {
      var ta = document.createElement("textarea");
      ta.value = txt;
      ta.setAttribute("readonly", "");
      ta.style.position = "fixed"; ta.style.top = "0"; ta.style.opacity = "0";
      document.body.appendChild(ta);
      ta.select(); ta.setSelectionRange(0, txt.length);
      var done = false;
      try { done = document.execCommand("copy"); } catch (e) { done = false; }
      document.body.removeChild(ta);
      if (done) ok();
      else {
        var pre = document.createElement("pre");
        pre.className = "fallback";
        pre.textContent = txt;
        $("copyMsg").textContent = "Kunde inte kopiera automatiskt. Markera texten nedan och kopiera den.";
        var old = document.querySelector("pre.fallback");
        if (old) old.remove();
        $("copyMsg").parentNode.appendChild(pre);
      }
    }
    if (navigator.clipboard && navigator.clipboard.writeText) {
      navigator.clipboard.writeText(txt).then(ok, fallback);
    } else fallback();
  }

  function download(name, text, type) {
    var blob = new Blob([text], { type: type || "text/plain;charset=utf-8" });
    var url = URL.createObjectURL(blob);
    var a = document.createElement("a");
    a.href = url; a.download = name;
    document.body.appendChild(a); a.click();
    setTimeout(function () { document.body.removeChild(a); URL.revokeObjectURL(url); }, 500);
  }

  $("copyBtn").onclick = copyText;
  $("downloadBtn").onclick = function () {
    if (!DATA) return;
    download("kursstatistik-" + SEL + "-" + (DATA.generated || "").slice(0, 10) + ".txt", buildText());
    $("copyMsg").textContent = "Filen har laddats ner. Bifoga den i AI-tjänsten tillsammans med din skärmdump.";
  };

  /* ---------------- handelslogg, bara i webbläsaren ---------------- */
  var TKEY = "kursstatistik_handelslogg_v1";
  function readTrades() {
    try { var v = JSON.parse(localStorage.getItem(TKEY) || "[]"); return Array.isArray(v) ? v : []; } catch (e) { return []; }
  }
  function saveTrades(v) {
    try { localStorage.setItem(TKEY, JSON.stringify(v)); return true; } catch (e) { $("tradeMsg").textContent = "Kunde inte spara i webbläsaren."; return false; }
  }
  function renderTrades() {
    var v = readTrades();
    var h = ['<thead><tr><th>Datum</th><th>Tillgång</th><th>Typ</th><th>Köp</th><th>Sälj</th><th>Resultat kr</th><th>Anteckning</th><th></th></tr></thead><tbody>'];
    if (!v.length) h.push('<tr><td colspan="8" class="muted">Inga sparade affärer.</td></tr>');
    v.slice().reverse().forEach(function (t) {
      h.push("<tr><td>" + esc(t.datum) + "</td><td>" + esc(t.tillgang) + "</td><td>" + esc(t.typ) + "</td><td>" + esc(t.kop) + "</td><td>" + esc(t.salj) + "</td><td>" + esc(t.resultat) + '</td><td style="white-space:normal;text-align:left">' + esc(t.anteckning) + '</td><td><button class="del" data-id="' + esc(t.id) + '" type="button">Ta bort</button></td></tr>');
    });
    h.push("</tbody>");
    $("trades").innerHTML = h.join("");
    Array.prototype.forEach.call($("trades").querySelectorAll(".del"), function (b) {
      b.onclick = function () {
        if (!confirm("Ta bort den här affären ur loggen?")) return;
        saveTrades(readTrades().filter(function (t) { return t.id !== b.getAttribute("data-id"); }));
        renderTrades();
      };
    });
  }
  $("tradeForm").onsubmit = function (ev) {
    ev.preventDefault();
    var v = readTrades();
    v.push({ id: String(Date.now()) + Math.random().toString(16).slice(2), datum: $("tDate").value, tillgang: $("tAsset").value, typ: $("tSide").value, kop: $("tBuy").value.trim(), salj: $("tSell").value.trim(), resultat: $("tRes").value.trim(), anteckning: $("tNote").value.trim() });
    if (saveTrades(v)) $("tradeMsg").textContent = "Sparat i den här webbläsaren.";
    $("tradeForm").reset();
    renderTrades();
  };
  $("exportBtn").onclick = function () {
    download("handelslogg-" + new Date().toISOString().slice(0, 10) + ".json", JSON.stringify(readTrades(), null, 1), "application/json");
    $("tradeMsg").textContent = "Loggen har exporterats som fil.";
  };
  $("importFile").onchange = function (ev) {
    var f = ev.target.files && ev.target.files[0];
    if (!f) return;
    var rd = new FileReader();
    rd.onload = function () {
      try {
        var arr = JSON.parse(rd.result);
        if (!Array.isArray(arr)) throw new Error("fel format");
        var cur = readTrades();
        var ids = {};
        cur.forEach(function (t) { ids[t.id] = true; });
        var added = 0;
        arr.forEach(function (t) {
          if (!t || typeof t !== "object") return;
          if (!t.id) t.id = String(Date.now()) + Math.random().toString(16).slice(2);
          if (ids[t.id]) return;
          cur.push(t); ids[t.id] = true; added++;
        });
        saveTrades(cur);
        renderTrades();
        $("tradeMsg").textContent = "Importerade " + added + " affärer.";
      } catch (e) {
        $("tradeMsg").textContent = "Filen kunde inte läsas som en exporterad logg.";
      }
      ev.target.value = "";
    };
    rd.readAsText(f);
  };
  try { $("tDate").value = new Date().toLocaleDateString("sv-SE"); } catch (e) {}
  renderTrades();
  load();
})();
