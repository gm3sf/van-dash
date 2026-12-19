#!/usr/bin/env python3
# Kitchen Sonos -> Tidbyt "now playing". Runs on the hub Mac.
import base64, calendar, json, os, re, subprocess, sys, threading, time, urllib.parse, urllib.request

HOME = os.path.expanduser("~/nowplaying")
HA = "http://192.168.68.20"
SPEAKER = "media_player.house_kitchen_house_kitchen"
INSTALL_ID = "nowplaying"
DELAY = 99         # Sonos plays SiriusXM this many seconds behind the live song list
POLL = 2           # seconds between Home Assistant checks
XM_EVERY = 15      # seconds between song lookups on xmplaylist

S = {}
for l in open(os.path.join(HOME, "secrets.env")):
    if "=" in l:
        k, v = l.strip().split("=", 1)
        S[k] = v.strip()
TIDBYT = "https://api.tidbyt.com/v0/devices/" + S["TIDBYT_DEVICE_ID"]


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def call(url, hdr=None, data=None, method=None):
    h = {"User-Agent": "gus-nowplaying/1.0"}
    h.update(hdr or {})
    body = None
    if data is not None:
        body = json.dumps(data).encode()
        h["Content-Type"] = "application/json"
    r = urllib.request.Request(url, data=body, headers=h, method=method)
    with urllib.request.urlopen(r, timeout=20) as resp:
        t = resp.read()
        return json.loads(t) if t else None


def ha(path, data=None):
    return call(HA + "/api/" + path, {"Authorization": "Bearer " + S["HA_TOKEN"]}, data)


def tidbyt(path="", data=None, method=None):
    return call(TIDBYT + path, {"Authorization": "Bearer " + S["TIDBYT_API_KEY"]}, data, method)


stations, stations_at = {}, 0


def station_for(number):
    global stations, stations_at
    if not stations or time.time() - stations_at > 86400:
        d = call("https://xmplaylist.com/api/station")
        lst = d if isinstance(d, list) else d.get("results", [])
        stations = {str(s.get("number")): s for s in lst}
        stations_at = time.time()
    return stations.get(str(number))


def xm_tracks(deeplink):
    d = call("https://xmplaylist.com/api/station/" + deeplink)
    out = []
    for r in d.get("results") or []:
        t = r.get("track") or {}
        sp = r.get("spotify") or {}
        try:
            start = calendar.timegm(time.strptime(r["timestamp"][:19], "%Y-%m-%dT%H:%M:%S"))
        except Exception:
            continue
        out.append({"start": start,
                    "artist": ", ".join(t.get("artists") or []),
                    "song": t.get("title") or "",
                    "art": sp.get("albumImageMedium") or ""})
    out.sort(key=lambda x: -x["start"])
    return out


def heard_now(tracks):
    # the newest song that started at least DELAY seconds ago = what the Sonos is playing
    for tr in tracks:
        if tr["start"] + DELAY <= time.time():
            return tr
    return tracks[-1] if tracks else None


COLORS_FILE = os.path.join(HOME, "colors3.json")
try:
    colors = json.load(open(COLORS_FILE))
except Exception:
    colors = {}


def edge_color(path):
    # most common colour around the edge of the logo = its background
    d = open(path, "rb").read()
    u = lambda a, b: int.from_bytes(d[a:b], "little")
    off, hsize, w, h, bpp, comp = u(10, 14), u(14, 18), u(18, 22), int.from_bytes(d[22:26], "little", signed=True), u(28, 30), u(30, 34)
    masks = [0xFF0000, 0xFF00, 0xFF, 0]
    if comp in (3, 6):
        masks = [u(54, 58), u(58, 62), u(62, 66), u(66, 70) if hsize >= 56 else 0]
    def ch(px, m):
        if not m:
            return 255
        sh = (m & -m).bit_length() - 1
        return ((px & m) >> sh) * 255 // (m >> sh)
    bp, H = bpp // 8, abs(h)
    row = (w * bp + 3) & ~3
    groups = {}
    for y in range(H):
        for x in range(w):
            px = int.from_bytes(d[off + y * row + x * bp: off + y * row + x * bp + bp], "little")
            r, g, b, a = (ch(px, m) for m in masks)
            if a < 128 or min(r, g, b) > 225 or max(r, g, b) < 30:
                continue
            groups.setdefault((r // 24, g // 24, b // 24), []).append((r, g, b))
    best = max(groups.values(), key=len)
    return tuple(sum(c[k] for c in best) // len(best) for k in range(3))


def channel_colors(st, pic=None):
    key = st.get("deeplink", "")
    if key in colors:
        return tuple(colors[key])
    try:
        url = (HA + pic if pic.startswith('/') else pic) if pic else re.findall(r'https?://[^"\s]+?\.(?:webp|png|jpe?g)', json.dumps(st))[0]
        raw, bmp = os.path.join(HOME, "logo.img"), os.path.join(HOME, "logo.bmp")
        hdr = {"User-Agent": "gus-nowplaying/1.0"}
        if pic and pic.startswith("/"):
            hdr["Authorization"] = "Bearer " + S["HA_TOKEN"]
        req = urllib.request.Request(url, headers=hdr)
        open(raw, "wb").write(urllib.request.urlopen(req, timeout=20).read())
        subprocess.run(["sips", "-s", "format", "bmp", "-z", "32", "32", raw, "--out", bmp], check=True, capture_output=True)
        r, g, b = edge_color(bmp)
    except Exception as x:
        log("logo colour error:", x)
        return ("#333333", "#ffffff")
    bg = "#%02x%02x%02x" % (r, g, b)
    fg = "#000000" if 0.299 * r + 0.587 * g + 0.114 * b > 150 else "#ffffff"
    colors[key] = [bg, fg]
    json.dump(colors, open(COLORS_FILE, "w"))
    log("channel colour for", key, bg)
    return (bg, fg)


def push(channel, artist, song, bg, fg):
    out = os.path.join(HOME, "frame.webp")
    subprocess.run([os.path.join(HOME, "pixlet"), "render", os.path.join(HOME, "nowplaying.star"),
                    "channel=" + channel, "artist=" + artist, "song=" + song,
                    "bg=" + bg, "fg=" + fg, "-o", out],
                   check=True, capture_output=True)
    img = base64.b64encode(open(out, "rb").read()).decode()
    tidbyt("/push", {"image": img, "installationID": INSTALL_ID, "background": False})


def clear():
    try:
        tidbyt("/installations/" + INSTALL_ID, method="DELETE")
    except Exception:
        pass  # already gone


TUNESHINE = "http://192.168.68.120"
TS = os.path.join(HOME, "ts")


def tuneshine_show(url, artist, song):
    hdr = {"User-Agent": "gus-nowplaying/1.0"}
    if url.startswith("/"):
        url, hdr["Authorization"] = HA + url, "Bearer " + S["HA_TOKEN"]
    jpg, png, gif, webp = (os.path.join(TS, n) for n in ("art.jpg", "art.png", "back.gif", "flip.webp"))
    open(jpg, "wb").write(urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=45).read())
    subprocess.run(["sips", "-s", "format", "png", "-z", "64", "64", jpg, "--out", png], check=True, capture_output=True)
    px = os.path.join(HOME, "pixlet")
    subprocess.run([px, "render", os.path.join(TS, "back", "back.star"), "artist=" + artist, "song=" + song,
                    "-w", "64", "-t", "64", "--gif", "-o", gif], check=True, capture_output=True)
    b64 = lambda f: base64.b64encode(open(f, "rb").read()).decode()
    subprocess.run([px, "render", os.path.join(TS, "flip", "flip.star"), "cover=" + b64(png), "back=" + b64(gif),
                    "-w", "64", "-t", "64", "-d", "60000", "-o", webp], check=True, capture_output=True)
    bd = "gusboundary7MA4YWxk"
    body = (("--" + bd + "\r\nContent-Disposition: form-data; name=\"image\"; filename=\"art.webp\"\r\n"
             "Content-Type: image/webp\r\n\r\n").encode() + open(webp, "rb").read() + ("\r\n--" + bd + "--\r\n").encode())
    urllib.request.urlopen(urllib.request.Request(TUNESHINE + "/image", data=body, method="POST",
                           headers={"Content-Type": "multipart/form-data; boundary=" + bd}), timeout=20).read()


def tuneshine_clear():
    try:
        urllib.request.urlopen(urllib.request.Request(TUNESHINE + "/image", data=b"{}", method="DELETE",
                               headers={"Content-Type": "application/json"}), timeout=10).read()
    except Exception as x:
        log("Tuneshine clear error:", x)


def itunes_cover(artist, song):
    # Apple's free music search: usually under a second
    try:
        a0 = artist.split(",")[0].split("&")[0].strip()
        s0 = re.sub(r"\s*[\(\[].*?[\)\]]|\s+-\s+.*$", "", song).strip()
        d = call("https://itunes.apple.com/search?" + urllib.parse.urlencode({"term": a0 + " " + s0, "entity": "song", "limit": 10}))
        res = d.get("results") or []
        best = next((r for r in res if a0.lower() in r.get("artistName", "").lower()), res[0] if res else None)
        return best["artworkUrl100"].replace("100x100bb", "300x300bb") if best else ""
    except Exception as x:
        log("cover lookup error:", x)
        return ""


def cover_to(url, artist, song, src):
    global ts_on
    try:
        tuneshine_show(url, artist, song)
        ts_on = True
        log("Tuneshine cover (" + src + "):", artist, "|", song)
    except Exception as x:
        log("Tuneshine error:", x, "| cover from", src)
    if ha_last:   # the dashboard shows our looked-up cover until Sonos's own arrives
        a2 = dict(ha_last[1])
        a2["cover"] = url if src == "lookup" else ""  # dashboard uses it for Spotify
        tell_ha(ha_last[0], a2)


YEARS_FILE = os.path.join(HOME, "years2.json")
try:
    years = json.load(open(YEARS_FILE))
except Exception:
    years = {}
YR = {"k": None, "y": 0}


def nz(s):
    return re.sub(r"[^a-z0-9]+", "", (s or "").lower().replace("&", "and"))


def song_info(artist, song, album=""):
    # Year: the earliest original album or single the song came out on (MusicBrainz), ignoring compilations,
    # live and acoustic versions; Apple's year only if MusicBrainz doesn't know.
    # Covers: front and back from the Cover Art Archive, only for the album that's actually playing
    # (Spotify), or for SiriusXM the song's original album; otherwise none.
    key = nz(artist) + "|" + nz(song) + "|" + nz(album)
    if key in years and ("c:" + key) in years:
        return years[key], years["c:" + key]
    a0 = artist.split(",")[0].split("&")[0].strip()
    t = re.sub(r"\s*[\(\[][^\)\]]*[\)\]]", "", song)
    t = re.sub(r"\s+-\s+.*$", "", t).strip() or song
    apple, mby, orig, rels = [], [], [], []
    try:
        d = call("https://itunes.apple.com/search?" + urllib.parse.urlencode({"term": a0 + " " + t, "entity": "song", "limit": 25}))
        for r in d.get("results") or []:
            if nz(r.get("trackName", "")) == nz(t) and nz(a0) in nz(r.get("artistName", "")):
                y = int(str(r.get("releaseDate", ""))[:4] or 0)
                if y > 1900:
                    apple.append(y)
    except Exception as x:
        log("year (apple):", x)
    q = 'recording:"' + t.replace('"', "") + '" AND artist:"' + a0.replace('"', "") + '"'
    d, mb_ok, err = {}, False, ""
    for attempt in range(3):   # MusicBrainz sometimes says "busy" (503): wait and ask again
        try:
            d = call("https://musicbrainz.org/ws/2/recording?" + urllib.parse.urlencode({"fmt": "json", "limit": 50, "query": q}),
                     {"User-Agent": "gus-home-nowplaying/1.0 (home dashboard)"})
            mb_ok = True
            break
        except Exception as x:
            err = x
            time.sleep(2)
    if not mb_ok:
        log("year (musicbrainz):", err)
    for r in d.get("recordings") or []:
        ac = " ".join(c.get("name") or (c.get("artist") or {}).get("name", "") for c in r.get("artist-credit") or [])
        if (r.get("score") or 0) < 80 or nz(r.get("title")) != nz(t) or nz(a0) not in nz(ac):
            continue
        y = int(str(r.get("first-release-date", ""))[:4] or 0)
        if y > 1900:
            mby.append(y)
        for rel in r.get("releases") or []:
            rg = rel.get("release-group") or {}
            plain = not rg.get("secondary-types")
            ry = int(str(rel.get("date") or "")[:4] or 0)
            if plain and rg.get("primary-type") in ("Album", "Single", "EP") and ry > 1900:
                orig.append(ry)
            rels.append({"id": rel.get("id"), "rg": rg.get("id"), "date": str(rel.get("date") or "9999"),
                         "album": plain and rg.get("primary-type") == "Album", "t": nz(rg.get("title") or rel.get("title"))})
    y = min(orig) if orig else min(mby) if mby else min(apple) if apple else 0
    alb = nz(re.sub(r"\s*[\(\[][^\)\]]*[\)\]]|\s+-\s+.*$", "", album)) if album else ""
    pool = [r for r in rels if r["album"] and r["id"]]
    if alb:
        pool = [r for r in pool if r["t"] == alb]
    elif pool:
        first = min(pool, key=lambda r: r["date"])["rg"]
        pool = [r for r in pool if r["rg"] == first]
    pool.sort(key=lambda r: r["date"])
    cv, seen = {}, set()
    for r in pool:
        if r["id"] in seen:
            continue
        seen.add(r["id"])
        if len(seen) > 8:
            break
        try:
            imgs = call("https://coverartarchive.org/release/" + r["id"]).get("images") or []
        except Exception:
            continue
        def pick(side):
            for i in imgs:
                if i.get(side):
                    th = i.get("thumbnails") or {}
                    return (th.get("1200") or th.get("large") or i.get("image") or "").replace("http://", "https://")
            return ""
        fr, bk = pick("front"), pick("back")
        if fr and bk:
            cv = {"front": fr, "back": bk}
            break
    if y:
        years[key] = y
    if mb_ok:   # only remember when MusicBrainz actually answered
        years["c:" + key] = cv
    json.dump(years, open(YEARS_FILE, "w"))
    return y, cv


def year_later(artist, song, album=""):
    def run():
        y, cv = song_info(artist, song, album)
        if (y or cv) and (artist, song) == ts_song:
            YR.update({"k": (artist, song), "y": y, "front": cv.get("front", ""), "back": cv.get("back", "")})
            log("year:", artist, "|", song, y or "?", "| front and back covers" if cv else "")
            if ha_last:
                tell_ha(ha_last[0], dict(ha_last[1]))
    threading.Thread(target=run, daemon=True).start()


def tell_ha(state, attrs):
    global ha_last
    if (attrs.get("artist", ""), attrs.get("title")) == YR["k"]:
        attrs["year"] = YR["y"]
        attrs["front_hi"], attrs["back_hi"] = YR.get("front", ""), YR.get("back", "")
    ha_last = (state, attrs)
    try:
        ha("states/sensor.kitchen_now_playing", {"state": state[:250], "attributes": attrs})
    except Exception as x:
        log("HA sensor error:", x)


shown = None        # what's on the Tidbyt now
not_playing = 0
last_xm, xm_list, xm_for = 0, [], None

log("started")
tuneshine_clear()
ts_on, ts_song, ts_ck, ha_last = False, None, None, None
while True:
    try:
        e = ha("states/" + SPEAKER)
        a = e.get("attributes", {})
        if e.get("state") == "playing":
            not_playing = 0
            title = a.get("media_channel") or a.get("media_title") or ""
            m = re.match(r"\s*CH\s*(\d+)\s*[-\u2013\u2014]\s*(.*)", title)
            if m:  # SiriusXM
                st = station_for(m.group(1))
                channel = re.sub(r"^The\s+", "", (st or {}).get("name") or m.group(2))
                if st and (time.time() - last_xm >= XM_EVERY or xm_for != st["deeplink"]):
                    xm_list = xm_tracks(st["deeplink"])
                    last_xm, xm_for = time.time(), st["deeplink"]
                info = heard_now(xm_list) if st else None
                artist = (info or {}).get("artist", "")
                song = (info or {}).get("song", "") or channel
                art = (info or {}).get("art", "")
                bg, fg = channel_colors(st, a.get("entity_picture")) if st else ("#333333", "#ffffff")
            else:  # Spotify, etc. - Sonos already knows the song
                channel = a.get("media_album_name") or a.get("app_name") or "Kitchen"
                artist = a.get("media_artist") or ""
                song = a.get("media_title") or ""
                art = ""
                bg, fg = "#333333", "#ffffff"
            now = (channel, artist, song, bg, fg)
            if now != shown:
                push(*now)
                shown = now
                log("showing:", channel, "|", artist, "|", song,
                    "| started live at", time.strftime("%H:%M:%S", time.localtime(info["start"])) if m and info else "")
                tell_ha(artist + " \u2013 " + song if artist else song,
                        {"channel": channel, "artist": artist, "title": song,
                         "entity_picture": art, "friendly_name": "Kitchen now playing"})
            # Cover for the Tuneshine and the dashboard. Sonos takes 15-20 s to hand over a Spotify cover,
            # so for Spotify look it up ourselves (under a second); Sonos's own cover is only the backup.
            pic = art or a.get("entity_picture") or ""
            if (artist, song) != ts_song:
                ts_song = (artist, song)
                if artist:
                    year_later(artist, song, "" if m else (a.get("media_album_name") or ""))
                url, src = (pic, "sonos") if m else (itunes_cover(artist, song), "lookup")
                if not url and pic:
                    url, src = pic, "sonos"
                if url:
                    cover_to(url, artist, song, src)
            if not pic and ts_on:
                tuneshine_clear()
                ts_on, ts_song, ts_ck = False, None, None
        else:
            not_playing += 1
            if shown and not_playing >= 2:
                clear()
                shown = None
                log("music stopped, cleared Tidbyt")
                if ts_on:
                    tuneshine_clear()
                    ts_on, ts_song, ts_ck = False, None, None
                tell_ha("off", {"friendly_name": "Kitchen now playing"})
    except Exception as x:
        log("error:", x)
    time.sleep(POLL)
