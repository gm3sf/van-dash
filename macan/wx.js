/* Weather heads-up for Macan Dash: official National Weather Service alerts plus the forecast
   along the route you've set (fog, snow, ice, storms, heavy rain, strong gusts), timed for when
   you'll get to each stretch. Shown as a capsule that stays until tapped away.
   Shared by the home screen and the big map (drive.html). */
(function (W) {
var LS = {
  get: function (k, d) { try { var v = localStorage.getItem(k); return v == null ? d : JSON.parse(v); } catch (e) { return d; } },
  set: function (k, v) { try { localStorage.setItem(k, JSON.stringify(v)); } catch (e) {} }
};
function distM(a, b) { var R = Math.PI / 180, dLa = (b[1] - a[1]) * R, dLo = (b[0] - a[0]) * R, s = Math.pow(Math.sin(dLa / 2), 2) + Math.cos(a[1] * R) * Math.cos(b[1] * R) * Math.pow(Math.sin(dLo / 2), 2); return 12742000 * Math.asin(Math.sqrt(s)); }
function to(ms) { var c = new AbortController(); setTimeout(function () { c.abort(); }, ms); return c.signal; }
function hm(t) { return new Date(t).toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); }
function hr(t) { var d = new Date(t); return d.getMinutes() ? hm(t) : d.toLocaleTimeString([], { hour: "numeric" }); }

/* points to check: along the rest of the route (about every 25 km, at most 8), or just where you are */
function samples(pos, route) {
  if (!route || !route.c || route.c.length < 2) return pos ? [{ ll: pos, m: 0, here: true }] : [];
  var c = route.c, cum = [0], i;
  for (i = 1; i < c.length; i++) cum.push(cum[i - 1] + distM(c[i - 1], c[i]));
  var tot = cum[cum.length - 1] || 1, start = 0, best = 1e18;
  if (pos) for (i = 0; i < c.length; i++) { var d = distM(pos, c[i]); if (d < best) { best = d; start = i; } }
  if (best > 3000) start = 0;
  var left = tot - cum[start], step = Math.max(8000, left / 7), out = [], next = cum[start], mpm = tot / Math.max(1, route.mn || tot / 1000);
  for (i = start; i < c.length; i++) if (cum[i] >= next) { out.push({ ll: c[i], m: (cum[i] - cum[start]) / mpm }); next = cum[i] + step; }
  var e = c[c.length - 1]; if (!out.length || out[out.length - 1].ll !== e) out.push({ ll: e, m: (tot - cum[start]) / mpm, end: true });
  if (pos && best <= 3000) out[0].here = true;
  return out.slice(0, 9);
}

/* what counts as worth a heads-up */
function kind(c, vis, pr, g) {
  if (c >= 95) return { k: "storm", t: "Thunderstorms", s: 4 };
  if (c === 56 || c === 57 || c === 66 || c === 67) return { k: "ice", t: "Freezing rain", s: 5 };
  if ((c >= 71 && c <= 77) || c === 85 || c === 86) return { k: "snow", t: "Snow", s: 4 };
  if (c === 45 || c === 48 || (vis != null && vis < 1000)) return { k: "fog", t: "Fog", s: 3 };
  if (c === 65 || c === 82 || c === 63 || c === 81 || pr >= 4) return { k: "rain", t: "Heavy rain", s: 2 };
  if (g >= 40) return { k: "wind", t: "Gusts " + Math.round(g) + " mph", s: 2 };
  return null;
}
function hourIdx(h, t) { var b = 0; for (var i = 0; i < h.time.length; i++) if (h.time[i] * 1000 <= t) b = i; return b; }

/* town names for the warnings, kept on the phone */
function place(ll) {
  var k = ll[1].toFixed(2) + "," + ll[0].toFixed(2), P = LS.get("mdWxPl", {});
  if (P[k]) return Promise.resolve(P[k]);
  return fetch("https://nominatim.openstreetmap.org/reverse?format=jsonv2&zoom=10&lat=" + ll[1] + "&lon=" + ll[0], { signal: to(8000) }).then(function (r) { return r.json(); }).then(function (j) {
    var a = j.address || {}, n = a.city || a.town || a.village || a.hamlet || a.county || "";
    n = n.replace(/ County$/, " County"); if (n) { P[k] = n; LS.set("mdWxPl", P); }
    return n;
  }).catch(function () { return ""; });
}

function forecast(S) {
  var u = "https://api.open-meteo.com/v1/forecast?latitude=" + S.map(function (s) { return s.ll[1].toFixed(4); }).join(",") + "&longitude=" + S.map(function (s) { return s.ll[0].toFixed(4); }).join(",") +
    "&hourly=weather_code,visibility,precipitation,wind_gusts_10m&wind_speed_unit=mph&forecast_days=2&timeformat=unixtime";
  return fetch(u, { signal: to(15000) }).then(function (r) { if (!r.ok) throw r.status; return r.json(); }).then(function (j) { return Array.isArray(j) ? j : [j]; });
}
function alerts(S) {
  var pts = [], seen = {};
  S.forEach(function (s) { var k = s.ll[1].toFixed(1) + "," + s.ll[0].toFixed(1); if (!seen[k]) { seen[k] = 1; pts.push(s); } });
  return Promise.all(pts.slice(0, 6).map(function (s) {
    return fetch("https://api.weather.gov/alerts/active?point=" + s.ll[1].toFixed(4) + "," + s.ll[0].toFixed(4), { headers: { Accept: "application/geo+json" }, signal: to(12000) })
      .then(function (r) { return r.ok ? r.json() : { features: [] }; }).then(function (j) { return (j.features || []).map(function (f) { return { p: f.properties || {}, s: s }; }); }).catch(function () { return []; });
  })).then(function (a) { return [].concat.apply([], a); });
}

function build(S) {
  var now = Date.now(), out = [], got = {};
  return Promise.all([forecast(S).catch(function () { return null; }), alerts(S)]).then(function (r) {
    var F = r[0], A = r[1], need = [];
    A.forEach(function (x) {
      var p = x.p, id = "nws|" + (p.id || p["@id"] || p.event);
      if (got[id] || /^(Test|Administrative)/.test(p.event || "")) return; got[id] = 1;
      var end = Date.parse(p.ends || p.expires || ""), sv = /Warning/.test(p.event) ? 6 : /Advisory|Watch/.test(p.event) ? 4 : 2;
      out.push({ id: id, txt: p.event + (end > now ? " · until " + hr(end) : ""), s: sv, t: now });
    });
    if (F && F.length === S.length) S.forEach(function (s, i) {
      var h = F[i] && F[i].hourly; if (!h) return;
      /* where you are now: anything coming in the next 6 hours; along the route: when you'll be there */
      var t0 = now + s.m * 60000, span = s.here ? 6 : 1;
      for (var n = 0; n < span; n++) {
        var t = t0 + n * 3600000, j = hourIdx(h, t), w = kind(h.weather_code[j], h.visibility ? h.visibility[j] : null, h.precipitation ? h.precipitation[j] || 0 : 0, h.wind_gusts_10m ? h.wind_gusts_10m[j] || 0 : 0);
        if (!w) continue;
        if (got[w.k]) break; got[w.k] = 1;
        var o = { id: w.k, k: w.k, kt: w.t, s: w.s, t: t, here: s.here && n >= 0 && s.m < 5, ll: s.ll, soon: n === 0 && s.m < 10 };
        out.push(o); need.push(o); break;
      }
    });
    return Promise.all(need.map(function (o) { return o.here ? Promise.resolve("") : place(o.ll).then(function (n) { o.pl = n; }); }));
  }).then(function () {
    out.forEach(function (o) {
      if (o.txt) return;
      var where = o.here ? " here" : o.pl ? " near " + o.pl : " ahead";
      o.txt = o.kt + where + " · " + (o.soon ? "now" : (o.here ? "from about " : "") + hr(o.t));
      o.id = o.k + "|" + (o.here ? "here" : o.pl || "") ;
    });
    out.sort(function (a, b) { return b.s - a.s || a.t - b.t; });
    return out.map(function (o) { return { id: o.id, txt: o.txt, s: o.s }; });
  });
}

/* one check every 10 minutes, or sooner after a new route or a long move; the result is shared by both pages */
var busy = null, subs = [];
function check(pos, route, force) {
  var rk = route && route.c ? route.c.length + ":" + route.c[route.c.length - 1].join(",") : "none", C = LS.get("mdWxC", null), now = Date.now();
  if (!force && C && C.rk === rk && now - C.at < 600000 && (!pos || !C.pos || distM(pos, C.pos) < 15000)) { show(C.list); return Promise.resolve(C.list); }
  if (busy) return busy;
  var S = samples(pos, route); if (!S.length) return Promise.resolve([]);
  busy = build(S).then(function (list) { LS.set("mdWxC", { at: Date.now(), rk: rk, pos: pos, list: list }); show(list); return list; })
    .catch(function () { return []; }).then(function (l) { busy = null; return l; });
  return busy;
}
function live(list) {
  var X = LS.get("mdWxDis", {}), now = Date.now(), K = LS.get("mdWxSkip", null), sk = K && now - K.t < 3600000 ? K.k : [];
  return (list || []).filter(function (w) { return !(X[w.id] && now - X[w.id] < 43200000) && sk.indexOf(w.id.split("|")[0]) < 0; });
}
function dismiss(id) { var X = LS.get("mdWxDis", {}), now = Date.now(); for (var k in X) if (now - X[k] > 86400000) delete X[k]; X[id] = now; LS.set("mdWxDis", X); var C = LS.get("mdWxC", null); show(C ? C.list : []); }

var ICO = '<svg viewBox="0 0 24 24" width="15" height="15" style="flex:none"><path d="M12 3.2 22 20.5H2z" fill="#f5a623" stroke="#f5a623" stroke-width="1.5" stroke-linejoin="round"/><path d="M12 9.5v5.2" stroke="#111" stroke-width="2.2" stroke-linecap="round"/><circle cx="12" cy="17.6" r="1.25" fill="#111"/></svg>';
var caps = [];
function show(list) {
  var L = live(list);
  caps.forEach(function (el) {
    if (!L.length) { el.style.display = "none"; el.dataset.id = ""; return; }
    var w = L[0]; el.dataset.id = w.id; el.style.display = "flex";
    el.innerHTML = ICO + '<span class="wxT"></span>' + (L.length > 1 ? '<span class="wxM">+' + (L.length - 1) + "</span>" : "");
    el.querySelector(".wxT").textContent = w.txt;
  });
  subs.forEach(function (f) { try { f(L); } catch (e) {} });
}
function mount(parent, css) {
  var el = document.createElement("div"); el.className = "wxCap"; el.setAttribute("role", "button"); el.setAttribute("aria-label", "Weather warning. Tap to dismiss");
  el.style.cssText = "display:none;align-items:center;gap:7px;padding:6px 12px 6px 9px;background:rgba(8,8,9,.9);border:1.5px solid #f5a623;border-radius:999px;color:#fff;font-size:12px;letter-spacing:.06em;text-transform:uppercase;white-space:nowrap;box-shadow:0 4px 16px rgba(0,0,0,.55);cursor:pointer;z-index:30;box-sizing:border-box;" + (css || "");
  if (!document.getElementById("wxCss")) { var st = document.createElement("style"); st.id = "wxCss"; st.textContent = ".wxCap .wxT{overflow:hidden;text-overflow:ellipsis;min-width:0}.wxCap .wxM{flex:none;color:#f5a623;font-size:11px}"; document.head.appendChild(st); }
  ["pointerdown", "pointerup", "touchstart", "touchend", "click"].forEach(function (ev) { el.addEventListener(ev, function (e) { e.stopPropagation(); if (ev === "click" && el.dataset.id) dismiss(el.dataset.id); }, ev.indexOf("touch") === 0 ? { passive: true } : false); });
  parent.appendChild(el); caps.push(el);
  var C = LS.get("mdWxC", null); if (C) show(C.list);
  return el;
}
addEventListener("storage", function (e) { if (e.key === "mdWxC" || e.key === "mdWxDis" || e.key === "mdWxSkip") { var C = LS.get("mdWxC", null); show(C ? C.list : []); } });
W.MDW = { refresh: function () { var C = LS.get("mdWxC", null); show(C ? C.list : []); }, check: check, mount: mount, dismiss: dismiss, onChange: function (f) { subs.push(f); }, _samples: samples, _kind: kind };
})(window);
