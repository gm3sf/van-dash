/* Shared map looks for Macan Dash: the four styles and how Light grey / Slate blue are coloured.
   Used by the full map page (drive.html) and by the round map in the 911's dial. */
(function (W) {
const ESRI = "https://server.arcgisonline.com/ArcGIS/rest/services/World_Imagery/MapServer/tile/{z}/{y}/{x}";
const DEM = "https://s3.amazonaws.com/elevation-tiles-prod/terrarium/{z}/{x}/{y}.png";
const SAT = {version:8, glyphs:"https://tiles.openfreemap.org/fonts/{fontstack}/{range}.pbf",
  sources:{sat:{type:"raster",tiles:[ESRI],tileSize:256,maxzoom:19,attribution:"Imagery © Esri, Maxar, Earthstar Geographics"},
    dem:{type:"raster-dem",tiles:[DEM],tileSize:256,encoding:"terrarium",maxzoom:14,attribution:"Terrain: Mapzen / AWS"},
    om:{type:"vector",url:"https://tiles.openfreemap.org/planet",attribution:"© OpenStreetMap"}},
  layers:[{id:"sat",type:"raster",source:"sat",paint:{"raster-saturation":-0.15,"raster-contrast":0.08}},
    {id:"hill",type:"hillshade",source:"dem",paint:{"hillshade-exaggeration":0.35,"hillshade-shadow-color":"#000","hillshade-highlight-color":"#fff"}},
    {id:"satRd",type:"line",source:"om","source-layer":"transportation",minzoom:13,filter:["!in","class","rail","transit","ferry"],paint:{"line-color":"#ffffff","line-opacity":["interpolate",["linear"],["zoom"],13,0.12,17,0.3],"line-width":["interpolate",["linear"],["zoom"],13,0.6,18,2.5]}},
    {id:"satRdN",type:"symbol",source:"om","source-layer":"transportation_name",minzoom:12,layout:{"symbol-placement":"line","text-field":["coalesce",["get","name:en"],["get","name"]],"text-font":["Noto Sans Bold"],"text-size":["interpolate",["linear"],["zoom"],12,10,17,14],"text-letter-spacing":0.06,"text-max-angle":35},paint:{"text-color":["match",["get","class"],["path","track"],"#ffe7a8","#ffffff"],"text-halo-color":"rgba(0,0,0,.85)","text-halo-width":1.6}},
    {id:"satWater",type:"symbol",source:"om","source-layer":"water_name",layout:{"text-field":["coalesce",["get","name:en"],["get","name"]],"text-font":["Noto Sans Italic"],"text-size":12},paint:{"text-color":"#cfe6ff","text-halo-color":"rgba(0,0,0,.8)","text-halo-width":1.4}},
    {id:"satPark",type:"symbol",source:"om","source-layer":"park",minzoom:9,layout:{"text-field":["coalesce",["get","name:en"],["get","name"]],"text-font":["Noto Sans Bold"],"text-size":12,"text-transform":"uppercase","text-letter-spacing":0.1},paint:{"text-color":"#d9f2c9","text-halo-color":"rgba(0,0,0,.85)","text-halo-width":1.5}},
    {id:"satPlace",type:"symbol",source:"om","source-layer":"place",filter:["in","class","city","town","village","hamlet","suburb","neighbourhood"],layout:{"text-field":["coalesce",["get","name:en"],["get","name"]],"text-font":["Noto Sans Bold"],"text-size":["match",["get","class"],"city",16,"town",14,12],"text-transform":"uppercase","text-letter-spacing":0.12},paint:{"text-color":"#ffffff","text-halo-color":"rgba(0,0,0,.85)","text-halo-width":1.8}}]};
const S = {
  pd:{t:"Light grey",style:"https://tiles.openfreemap.org/styles/liberty",ac:"#d5001c",pitch:50,
      land:"#f0efeb",res:"#e6e4df",park:"#cfe6bd",grass:"#d9ecc9",wood:"#b5d8a0",water:"#a3caea",bld:"#d6d2ca",bld3:"#dcd8cf",
      road:"#ffffff",out:"#a9aeb5",major:"#f7cf8f",majOut:"#d6ad6a",label:"#25282d",halo:"#ffffff",ow:0.75,mw:0.9},
  md:{t:"Slate blue",style:"https://tiles.openfreemap.org/styles/liberty",ac:"#e2001a",pitch:50,
      land:"#34445a",res:"#3a4b62",park:"#557a5c",grass:"#5b8062",wood:"#4d7253",water:"#6c9fcf",bld:"#4a5c74",bld3:"#5b6d86",
      road:"#ffffff",out:"#0d1218",major:"#f2a93b",majOut:"#0d1218",label:"#ffffff",halo:"#18212c",ow:1.1,mw:1.4},
  lib:{t:"3D view",style:"https://tiles.openfreemap.org/styles/liberty",ac:"#d5001c",pitch:60,soft:true},
  sat:{t:"Satellite · terrain",style:SAT,ac:"#d5001c",pitch:65,terrain:true}
};
function tint(map, k){
  const s = S[k];
  if (s.soft) { for (const l of map.getStyle().layers) { if (l.type !== "line" || !/motorway|trunk|primary/.test(l.id) || /label|shield/.test(l.id)) continue; try { map.setPaintProperty(l.id, "line-color", /casing/.test(l.id) ? "#d6ad6a" : "#f7cf8f"); } catch (e) {} } return; }
  if (!s.road) return;
  const set = (id, p, v) => { try { map.setPaintProperty(id, p, v); } catch (e) {} };
  const ROAD = /road|highway|street|bridge|tunnel/, SKIP = /rail|path|pier|area|track|ferry|aeroway|label|shield|oneway|transit|cable/;
  const MAJ = /motorway|trunk|primary/;
  for (const l of map.getStyle().layers) {
    const id = l.id, t = l.type;
    if (/_ol$/.test(id)) { set(id, "line-color", MAJ.test(id) ? s.majOut : s.out); continue; }
    if (t === "background") set(id, "background-color", s.land);
    else if (t === "raster") set(id, "raster-opacity", 0.25);
    else if (t === "fill") {
      if (/water|ocean|lake/.test(id)) set(id, "fill-color", s.water);
      else if (/wood|forest/.test(id)) set(id, "fill-color", s.wood);
      else if (/grass|meadow|wetland|farm|scrub/.test(id)) set(id, "fill-color", s.grass);
      else if (/park|garden|golf|pitch|cemetery|landcover/.test(id)) set(id, "fill-color", s.park);
      else if (/building/.test(id)) set(id, "fill-color", s.bld);
      else if (/residential|landuse|hospital|school|commercial|industrial/.test(id)) set(id, "fill-color", s.res);
      set(id, "fill-opacity", 1); try { map.setPaintProperty(id, "fill-pattern", undefined); } catch (e) {}
    }
    else if (t === "fill-extrusion") set(id, "fill-extrusion-color", s.bld3);
    else if (t === "line") {
      if (/water|river|stream|canal/.test(id)) set(id, "line-color", s.water);
      else if (/park.*outline|boundary|admin/.test(id)) {}
      else if (ROAD.test(id) && !SKIP.test(id)) {
        if (/casing/.test(id)) { set(id, "line-opacity", 0); continue; }
        const maj = MAJ.test(id), w = l.paint && l.paint["line-width"];
        set(id, "line-color", maj ? s.major : s.road); set(id, "line-opacity", 1);
        if (w != null && !map.getLayer(id + "_ol")) {
          const o = { id: id + "_ol", type: "line", source: l.source, paint: { "line-color": maj ? s.majOut : s.out, "line-width": maj ? s.mw : s.ow, "line-gap-width": w } };
          if (l["source-layer"]) o["source-layer"] = l["source-layer"];
          if (l.filter) o.filter = l.filter; if (l.minzoom != null) o.minzoom = l.minzoom; if (l.maxzoom != null) o.maxzoom = l.maxzoom;
          o.layout = { "line-cap": "butt", "line-join": "round" };
          try { map.addLayer(o, id); } catch (e) {}
        }
      }
    }
    else if (t === "symbol") { set(id, "text-color", s.label); set(id, "text-halo-color", s.halo); set(id, "text-halo-width", 1.5); }
    if (t === "symbol" && l.layout && l.layout["text-field"]) { try { map.setLayoutProperty(id, "text-transform", "uppercase"); map.setLayoutProperty(id, "text-letter-spacing", 0.12); } catch (e) {} }
  }
}
/* satellite terrain and 3D buildings, after a style loads */
function extras(map, k) {
  if (S[k].terrain) { try { map.setTerrain({source:"dem",exaggeration:1.4}); } catch (e) {} }
  if (k === "lib") {
    const has = map.getStyle().layers.some(l => l.type === "fill-extrusion");
    if (!has && map.getSource("openmaptiles")) try { map.addLayer({id:"b3d",type:"fill-extrusion",source:"openmaptiles","source-layer":"building",minzoom:14,paint:{"fill-extrusion-color":"#c9c4bb","fill-extrusion-height":["coalesce",["get","render_height"],8],"fill-extrusion-base":["coalesce",["get","render_min_height"],0],"fill-extrusion-opacity":0.9}}); } catch (e) {}
  }
}
/* smooth arrow: between GPS readings (about 1 a second) the arrow keeps moving at your GPS speed and
   direction, and eases toward each new reading, so it glides steadily instead of stepping or surging.
   The map follows in the same frame. */
function glide(map, mk) {
  var cur = null, fix = null, raf = 0, prev = 0, camFn = null, turnTo = null, pinned = false;
  /* while the map follows you, the arrow (with its cone) is pinned in place on screen and the map moves under it,
     so it can't wobble against the map; it turns to your heading. Dragging the map hands it back to the map. */
  var ov = mk.getElement().cloneNode(true);
  ov.style.cssText = "position:absolute;left:0;top:0;pointer-events:none;z-index:2;display:none;will-change:transform";
  map.getContainer().appendChild(ov);
  /* hide the map's own copy with a rule the map can't undo (on 3D and satellite styles it resets opacity itself) */
  if (!document.getElementById("mdHidCss")) { var hs = document.createElement("style"); hs.id = "mdHidCss"; hs.textContent = ".mdHid{visibility:hidden!important}"; document.head.appendChild(hs); }
  function pin(on) { if (on === pinned) return; pinned = on; ov.style.display = on ? "block" : "none"; mk.getElement().classList.toggle("mdHid", on); }
  function ang(a, b, k) { var d = ((b - a + 540) % 360) - 180; return (a + d * k + 360) % 360; }
  function ahead(ll, h, m) { var r = h * Math.PI / 180; return [ll[0] + m * Math.sin(r) / (111320 * Math.cos(ll[1] * Math.PI / 180)), ll[1] + m * Math.cos(r) / 110540]; }
  function frame(now) {
    raf = 0;
    try { step(now); } catch (e) { pin(false); try { localStorage.setItem("mdMapErr", JSON.stringify({ t: Date.now(), m: String(e && e.message || e) })); } catch (x) {} }
  }
  function step(now) {
    var dt = prev ? Math.min(100, now - prev) : 16, busy = false; prev = now;
    if (fix && cur) {
      var age = Math.min(1.8, (now - fix.t) / 1000), tgt = fix.v > 0.7 ? ahead(fix.ll, fix.h, fix.v * age) : fix.ll;
      var a = 1 - Math.exp(-dt / 280), dx = tgt[0] - cur.ll[0], dy = tgt[1] - cur.ll[1];
      cur.ll = [cur.ll[0] + dx * a, cur.ll[1] + dy * a];
      var th = turnTo != null ? turnTo : fix.h, dh = ((th - cur.h + 540) % 360) - 180;
      cur.h = ang(cur.h, th, 1 - Math.exp(-dt / 320));
      if (fix.v > 0.7 || Math.abs(dx) + Math.abs(dy) > 2e-7 || Math.abs(dh) > 0.2) busy = true;
      try { mk.setLngLat(cur.ll); mk.setRotation(cur.h); } catch (e) {}
    }
    var c = cur && camFn ? camFn() : null;
    if (c && !map.isMoving()) {
      var f = Math.min(1, dt / 450), o = { center: cur.ll, bearing: c.rotate === false ? 0 : cur.h };
      var Z = map.getZoom(), P = map.getPitch(), pd = map.getPadding(), T = pd ? pd.top || 0 : 0;
      if (c.z != null && Math.abs(c.z - Z) > 0.003) { o.zoom = Z + (c.z - Z) * f; busy = true; }
      if (c.p != null && Math.abs(c.p - P) > 0.1) { o.pitch = P + (c.p - P) * f; busy = true; }
      var tp = c.pad || 0;
      if (Math.abs(tp - T) > 0.5) { o.padding = { top: T + (tp - T) * f, bottom: 0, left: 0, right: 0 }; busy = true; }
      else if (T !== tp) o.padding = { top: tp, bottom: 0, left: 0, right: 0 };
      map.jumpTo(o);
      var cv = map.getContainer(), w = cv.clientWidth, h = cv.clientHeight, pt = o.padding ? o.padding.top : T, pp = o.pitch != null ? o.pitch : P;
      ov.style.transform = "translate(" + (w / 2) + "px," + (pt + (h - pt) / 2) + "px) translate(-50%,-50%) rotateX(" + pp + "deg) rotateZ(" + ((cur.h - o.bearing + 720) % 360) + "deg)";
      pin(true);
    } else { pin(false); if (c) busy = true; }
    if (busy) raf = requestAnimationFrame(frame); else prev = 0;
  }
  function kick() { if (!raf) { prev = 0; raf = requestAnimationFrame(frame); } }
  return {
    /* ll: where you are; h: direction; jump: go straight there; v: speed in m/s (for moving between readings) */
    to: function (ll, h, jump, v) {
      /* parked: ignore the few feet GPS wanders, so the spot holds still */
      if (!jump && !(v > 0) && fix && !(fix.v > 0) && cur && dM(ll, fix.ll) < 6) { if (h != null) fix.h = h; kick(); return; }
      turnTo = null; fix = { ll: ll.slice(), h: h || 0, v: v > 0 ? v : 0, t: performance.now() };
      if (!cur || jump) { cur = { ll: ll.slice(), h: h || 0 }; try { mk.setLngLat(ll); mk.setRotation(h || 0); } catch (e) {} }
      kick();
    },
    turn: function (h) { if (!cur) return; turnTo = h; if (fix) fix.h = h; kick(); },
    snap: function () { if (fix) { cur = { ll: fix.ll.slice(), h: fix.h }; try { mk.setLngLat(cur.ll); mk.setRotation(cur.h); } catch (e) {} } },
    cam: function (fn) { camFn = fn; kick(); },
    kick: kick,
    pos: function () { return cur ? cur.ll : null; }
  };
}
/* put the arrow on the route line when GPS has you within ~60 ft of it (GPS is often a lane or two off) */
function dM(a, b) { var R = Math.PI / 180, x = (b[0] - a[0]) * R * Math.cos((a[1] + b[1]) * R / 2), y = (b[1] - a[1]) * R; return 6371000 * Math.sqrt(x * x + y * y); }
function snapTo(c, line, hint, maxM) {
  if (!line || line.length < 2) return null;
  var kx = 111320 * Math.cos(c[1] * Math.PI / 180), ky = 110540, best = null, n = line.length;
  function seg(i) {
    var a = line[i], b = line[i + 1], ax = (a[0] - c[0]) * kx, ay = (a[1] - c[1]) * ky, bx = (b[0] - c[0]) * kx, by = (b[1] - c[1]) * ky, vx = bx - ax, vy = by - ay, L = vx * vx + vy * vy;
    var t = L ? Math.max(0, Math.min(1, -(ax * vx + ay * vy) / L)) : 0, px = ax + vx * t, py = ay + vy * t, d = Math.sqrt(px * px + py * py);
    if (!best || d < best.d) best = { d: d, i: i, ll: [c[0] + px / kx, c[1] + py / ky], b: (Math.atan2(vx, vy) * 180 / Math.PI + 360) % 360 };
  }
  var lo = 0, hi = n - 1;
  if (hint != null && hint >= 0) { lo = Math.max(0, hint - 40); hi = Math.min(n - 1, hint + 120); }
  for (var i = lo; i < hi; i++) seg(i);
  if ((!best || best.d > (maxM || 20)) && (lo > 0 || hi < n - 1)) for (i = 0; i < n - 1; i++) seg(i);
  return best && best.d <= (maxM || 20) ? best : null;
}
/* phone mounted at an angle: learn how far its compass is from the real driving direction while moving,
   and use that correction when stopped */
function cmpLearn(gps, cmp) {
  var o = lsj("mdCmpOff"), d = ((gps - cmp + 540) % 360) - 180;
  var v = o && Date.now() - o.t < 30 * 86400000 ? o.o + (((d - o.o + 540) % 360) - 180) * 0.1 : d;
  try { localStorage.setItem("mdCmpOff", JSON.stringify({ o: (v + 540) % 360 - 180, t: Date.now(), n: (o && o.n || 0) + 1 })); } catch (e) {}
}
function cmpFix(cmp) { var o = lsj("mdCmpOff"); return o && o.n >= 5 && Date.now() - o.t < 30 * 86400000 ? (cmp + o.o + 360) % 360 : null; }
/* heading rules shared by both maps: GPS while moving (and teach the compass); stopped, corrected compass, else hold */
function heading(st, p) {
  var now = Date.now();
  if (p.hd != null && !isNaN(p.hd) && p.mph > 4) { if (p.mph > 8 && st.cmp != null && now - st.cmpAt < 3000 && now - (st.lrn || 0) > 2000) { st.lrn = now; cmpLearn(p.hd, st.cmp); } return p.hd; }
  if (p.mph <= 4 && st.cmp != null && now - st.cmpAt < 5000) { var h = cmpFix(st.cmp); if (h != null) return h; }
  return null;
}

/* ---- traffic (TomTom): colored slow roads, plus a halo under your route where it's slow ---- */
var TT = "Dn5W6ZqDcAV1o6aPqLHLshz7cxIXPptx";
function lsj(k) { try { return JSON.parse(localStorage.getItem(k)); } catch (e) { return null; } }
/* route sections TomTom marked slow: from the latest live check if fresh, else from when the route was picked */
function halo(route) {
  var fc = { type: "FeatureCollection", features: [] };
  if (!route || !route.c) return fc;
  var k = route.c[route.c.length - 1].join(","), L = lsj("mdTrLive");
  if (L && L.k === k && Date.now() - L.at < 900000) return L.fc;
  if (route.tr && route.at && Date.now() - route.at < 1800000) route.tr.forEach(function (x) {
    var seg = route.c.slice(x.s, x.e + 1); if (seg.length > 1) fc.features.push({ type: "Feature", properties: { m: x.m }, geometry: { type: "LineString", coordinates: seg } });
  });
  return fc;
}
function sections(pts, secs) {
  return { type: "FeatureCollection", features: (secs || []).filter(function (x) { return x.sectionType === "TRAFFIC"; }).map(function (x) {
    return { type: "Feature", properties: { m: x.magnitudeOfDelay || 1 }, geometry: { type: "LineString", coordinates: pts.slice(x.startPointIndex, x.endPointIndex + 1) } };
  }).filter(function (f) { return f.geometry.coordinates.length > 1; }) };
}
function traffic(map, on, fc, before) {
  try {
    if (!map.getSource("trf")) map.addSource("trf", { type: "raster", tileSize: 256, tiles: ["https://api.tomtom.com/traffic/map/4/tile/flow/relative-delay/{z}/{x}/{y}.png?key=" + TT + "&thickness=8"], attribution: "Traffic \u00a9 TomTom" });
    if (!map.getSource("trH")) map.addSource("trH", { type: "geojson", data: fc });
    else map.getSource("trH").setData(fc);
    var L = map.getStyle().layers, sym = L.find(function (l) { return l.type === "symbol"; }), b = before && map.getLayer(before) ? before : sym ? sym.id : undefined;
    if (!on) { if (map.getLayer("trf")) map.removeLayer("trf"); if (map.getLayer("trHalo")) map.removeLayer("trHalo"); return; }
    if (!map.getLayer("trf")) map.addLayer({ id: "trf", type: "raster", source: "trf", minzoom: 6, paint: { "raster-opacity": 0.9, "raster-fade-duration": 0 } }, b);
    /* amber where it's slow, deep purple where it's jammed; wide and soft so the red route stays on top */
    if (!map.getLayer("trHalo")) map.addLayer({ id: "trHalo", type: "line", source: "trH", layout: { "line-cap": "round", "line-join": "round" }, paint: { "line-color": ["case", [">=", ["get", "m"], 3], "#8a2be2", "#ffb000"], "line-opacity": 0.95, "line-blur": 1, "line-width": ["interpolate", ["linear"], ["zoom"], 8, 16, 12, 22, 18, 30] } }, b);
  } catch (e) {}
}
/* while you're on a route, every 3 minutes: TomTom's time for the rest of it in today's traffic and where it's slow
   (runs from whichever page is open; both read the result) */
var ltBusy = false;
function liveTraffic(pos, route) {
  if (!pos || !route || !route.c || route.c.length < 2 || ltBusy || document.hidden) return;
  var e = route.c[route.c.length - 1], k = e.join(","), L = lsj("mdTrLive"), Tr = lsj("mdTrTry") || 0, now = Date.now();
  if ((L && L.k === k && now - L.at < 180000) || now - Tr < 170000) return;
  if (!snapTo(pos, route.c, null, 400)) return;
  ltBusy = true; try { localStorage.setItem("mdTrTry", JSON.stringify(now)); } catch (x) {}
  fetch("https://api.tomtom.com/routing/1/calculateRoute/" + pos[1].toFixed(5) + "," + pos[0].toFixed(5) + ":" + e[1].toFixed(5) + "," + e[0].toFixed(5) + "/json?key=" + TT + "&traffic=true&travelMode=car&sectionType=traffic")
    .then(function (r) { if (!r.ok) throw 0; return r.json(); }).then(function (j) {
      var R = j.routes && j.routes[0]; if (!R) return;
      var P = [].concat.apply([], R.legs.map(function (l) { return l.points.map(function (q) { return [q.longitude, q.latitude]; }); }));
      localStorage.setItem("mdTrLive", JSON.stringify({ at: Date.now(), k: k, fc: sections(P, R.sections), mn: R.summary.travelTimeInSeconds / 60, dl: (R.summary.trafficDelayInSeconds || 0) / 60, mi: R.summary.lengthInMeters / 1609.34 }));
    }).catch(function () {}).then(function () { ltBusy = false; });
}
W.MDS = { snapTo: snapTo, heading: heading, liveTraffic: liveTraffic, S: S, tint: tint, extras: extras, glide: glide, TT: TT, halo: halo, sections: sections, traffic: traffic };
})(window);
