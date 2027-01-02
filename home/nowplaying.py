#!/usr/bin/env python3
# Kitchen Sonos -> Tidbyt / Tuneshine "now playing", plus the real SiriusXM song for every speaker. Runs on the hub Mac.
# Kept in GitHub (gm3sf/van-dash, home/nowplaying.py). Passwords and keys are NOT in here: they stay in secrets.env on the hub.
import base64, calendar, math, concurrent.futures, html, json, os, re, socket, subprocess, sys, threading, time, urllib.error, urllib.parse, urllib.request
import xml.etree.ElementTree as ET

HOME = os.path.expanduser("~/nowplaying")
HA = "http://192.168.68.20"
SPEAKER = "media_player.house_kitchen_house_kitchen"
INSTALL_ID = "nowplaying"
DELAY = 99         # Sonos plays SiriusXM this many seconds behind the live song list
POLL = 2           # seconds between Home Assistant checks
XM_EVERY = 15      # seconds between song lookups on xmplaylist (per channel)
ALL_EVERY = 5      # seconds between checks of every speaker (sensor.sxm_now_playing for the dashboard)
CH_RE = r"\s*CH\s*(\d+)\s*[-\u2013\u2014]\s*(.*)"

S = {}
# forgiving: CR or LF line ends, stray spaces, "export ", quotes and TextEdit's curly quotes are all fine
for l in open(os.path.join(HOME, "secrets.env"), encoding="utf-8", errors="ignore").read().replace("\r", "\n").split("\n"):
    if "=" in l:
        k, v = l.strip().split("=", 1)
        k = k.strip().replace("export ", "").strip().upper()
        S[k] = v.strip().strip('"\'\u201c\u201d\u2018\u2019')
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


xm_cache = {}   # deeplink -> (fetched at, tracks); speakers on the same channel share one lookup


def xm_get(deeplink):
    c = xm_cache.get(deeplink)
    if not c or time.time() - c[0] >= XM_EVERY:
        c = (time.time(), xm_tracks(deeplink))
        xm_cache[deeplink] = c
    return c[1]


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


# The Tuneshine only switches pictures between frames, and the encoder merges identical frames, so the old flip
# animation held the cover as ONE 20-second frame: a new song's cover waited up to 20 s. Here a corner pixel is
# shaded a touch differently every second (invisible), so frames are at most 1 s long and a new cover shows within ~1 s.
FLIP_STAR = """load("render.star", "render")
load("encoding/base64.star", "base64")

COVER_FRAMES = 150   # 15 seconds on the album cover before it flips to the name side
BACK_FRAMES = 70     # 7 seconds
SQUEEZE = [58, 48, 34, 18, 6]
TICK = ["#0000000a", "#00000016"]

def face(src, w, i = 0):
    if w >= 64:
        img = render.Image(src = src, width = 64, height = 64)
    else:
        img = render.Box(width = 64, height = 64, color = "#000000", child = render.Image(src = src, width = w, height = 64))
    return render.Stack(children = [img, render.Box(width = 1, height = 1, color = TICK[(i // 10) % 2])])

def main(config):
    cover = base64.decode(config.get("cover", ""))
    back = base64.decode(config.get("back", ""))
    f = [face(cover, 64, i) for i in range(COVER_FRAMES)]
    f += [face(cover, w) for w in SQUEEZE]
    f += [face(back, w) for w in reversed(SQUEEZE)]
    f += [face(back, 64, i) for i in range(BACK_FRAMES)]
    f += [face(back, w) for w in SQUEEZE]
    f += [face(cover, w) for w in reversed(SQUEEZE)]
    return render.Root(delay = 100, child = render.Animation(children = f))
"""


COVER_STAR = """load("render.star", "render")
load("encoding/base64.star", "base64")

def main(config):
    return render.Root(child = render.Image(src = base64.decode(config.get("cover")), width = 64, height = 64))
"""


def tuneshine_post(webp):
    bd = "gusboundary7MA4YWxk"
    body = (("--" + bd + "\r\nContent-Disposition: form-data; name=\"image\"; filename=\"art.webp\"\r\n"
             "Content-Type: image/webp\r\n\r\n").encode() + open(webp, "rb").read() + ("\r\n--" + bd + "--\r\n").encode())
    urllib.request.urlopen(urllib.request.Request(TUNESHINE + "/image", data=body, method="POST",
                           headers={"Content-Type": "multipart/form-data; boundary=" + bd}), timeout=20).read()


def tuneshine_show(url, artist, song):
    hdr = {"User-Agent": "gus-nowplaying/1.0"}
    if url.startswith("/"):
        url, hdr["Authorization"] = HA + url, "Bearer " + S["HA_TOKEN"]
    jpg, png, gif, webp, still = (os.path.join(TS, n) for n in ("art.jpg", "art.png", "back.gif", "flip.webp", "still.webp"))
    open(jpg, "wb").write(urllib.request.urlopen(urllib.request.Request(url, headers=hdr), timeout=45).read())
    subprocess.run(["sips", "-s", "format", "png", "-z", "64", "64", jpg, "--out", png], check=True, capture_output=True)
    px = os.path.join(HOME, "pixlet")
    b64 = lambda f: base64.b64encode(open(f, "rb").read()).decode()
    fs = os.path.join(TS, "flip", "flip.star")
    if not os.path.exists(fs) or open(fs).read() != FLIP_STAR:
        os.makedirs(os.path.dirname(fs), exist_ok=True)
        open(fs, "w").write(FLIP_STAR)
    subprocess.run([px, "render", os.path.join(TS, "back", "back.star"), "artist=" + artist, "song=" + song,
                    "-w", "64", "-t", "64", "--gif", "-o", gif], check=True, capture_output=True)
    subprocess.run([px, "render", os.path.join(TS, "flip", "flip.star"), "cover=" + b64(png), "back=" + b64(gif),
                    "-w", "64", "-t", "64", "-d", "60000", "-o", webp], check=True, capture_output=True)
    tuneshine_post(webp)


def tuneshine_clear():
    try:
        urllib.request.urlopen(urllib.request.Request(TUNESHINE + "/image", data=b"{}", method="DELETE",
                               headers={"Content-Type": "application/json"}), timeout=10).read()
    except Exception as x:
        log("Tuneshine clear error:", x)


# album names that mean "not the original album": live recordings, hits collections and the like
LIVEWORDS = re.compile(r"\b(live|concert|unplugged|tour|in session|bbc)\b", re.I)
COMPWORDS = re.compile(r"\b(greatest|hits|best of|the best|collection|essential|anthology|retrospective|gold|"
                       r"definitive|ultimate|singles|platinum|icon|playlist|now that|chronicles|story|years|karaoke|tribute|lullaby|"
                       r"in the style of|made famous|originally performed|kidz?|piano|orchestral|symphon|string quartet|"
                       r"workout|party|lounge|chill|covers?)\b", re.I)
VERWORDS = re.compile(r"\b(live|version|remix|mix|acoustic|demo|edit|unplugged|session|re-?recorded|instrumental)\b", re.I)


def is_version(title):
    # a live, remix or other version only when the tag is set off: "Song (Live)", "Song [Remix]", "Song - Live at ...".
    # A word inside the title itself doesn't count: "Why Can't We Live Together", "Live and Let Die".
    title = title or ""
    tags = re.findall(r"[\(\[]([^\)\]]*)", title) + re.findall(r"\s[-\u2013\u2014]\s+(.*)$", title)
    return any(VERWORDS.search(t) for t in tags)


def itunes_cover(artist, song, album="", year=0):
    # Apple's free music search: usually under a second. Picks the song's ORIGINAL album: the oldest release,
    # skipping live albums and hits collections, unless the song or the album playing is itself a live or other version.
    try:
        a0 = artist.split(",")[0].split("&")[0].strip()
        s0 = re.sub(r"\s*[\(\[].*?[\)\]]|\s+-\s+.*$", "", song).strip()
        d = call("https://itunes.apple.com/search?" + urllib.parse.urlencode({"term": a0 + " " + s0, "entity": "song", "limit": 25}))
        res = [r for r in (d.get("results") or []) if nz(a0) in nz(r.get("artistName", ""))]
        if not res:
            return ""
        same = [r for r in res if nz(r.get("trackName", "")) == nz(s0)] or res
        special = is_version(song) or bool(album and LIVEWORDS.search(album))
        if special and album:   # a live or special version: use the album that's actually playing when Apple has it
            hit = next((r for r in res if nz(r.get("trackName", "")).startswith(nz(s0)) and nz(r.get("collectionName", "")) == nz(album)), None)
            if hit:
                return hit["artworkUrl100"].replace("100x100bb", "300x300bb")
        def plain(r):
            c = r.get("collectionName", "")
            va = "various" in (r.get("collectionArtistName") or "").lower()   # a various-artists compilation
            return not va and not LIVEWORDS.search(c) and not COMPWORDS.search(c) and not is_version(r.get("trackName", ""))
        pool = [r for r in same if plain(r)] if not special else \
            [r for r in same if LIVEWORDS.search(r.get("collectionName", "")) or is_version(r.get("trackName", ""))]
        pool = pool or same
        if year and not special:   # cross-check with the song's original year (MusicBrainz): an album from that year wins,
            ry = lambda r: int(str(r.get("releaseDate") or "0")[:4] or 0)   # even if its name sounded like a collection
            near = [r for r in same if abs(ry(r) - year) <= 1 and not LIVEWORDS.search(r.get("collectionName", ""))
                    and "various" not in (r.get("collectionArtistName") or "").lower()]
            near = [r for r in near if r in pool] or near
            if near:
                pool = near
        best = min(pool, key=lambda r: str(r.get("releaseDate") or "9999"))
        return best["artworkUrl100"].replace("100x100bb", "300x300bb")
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
years_lock = threading.Lock()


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
    with years_lock:
        if y:
            years[key] = y
        if mb_ok:   # only remember when MusicBrainz actually answered
            years["c:" + key] = cv
        json.dump(years, open(YEARS_FILE, "w"))
    return y, cv


LAST_COVER = {"k": None, "url": ""}


def year_later(artist, song, album="", lookup=False):
    def run():
        y, cv = song_info(artist, song, album)
        if lookup and y and (artist, song) == ts_song:   # now that we know the year, make sure the cover is from that album
            url2 = itunes_cover(artist, song, album, y)
            if url2 and LAST_COVER["k"] == (artist, song) and url2 != LAST_COVER["url"]:
                LAST_COVER["url"] = url2
                cover_to(url2, artist, song, "lookup")
                log("cover matched to", y, "album:", artist, "|", song)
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


# ---------- every speaker: the real song on each SiriusXM channel a speaker is leading (or playing alone) ----------
year_q, year_wanted = [], set()


def want_year(artist, song):
    k = nz(artist) + "|" + nz(song) + "|"
    if k in year_wanted:
        return
    year_wanted.add(k)
    year_q.append((artist, song))


def year_worker():   # one lookup at a time, so MusicBrainz isn't flooded
    while True:
        if year_q:
            artist, song = year_q.pop(0)
            try:
                song_info(artist, song)
            except Exception as x:
                log("year (all speakers):", x)
            time.sleep(2)
        else:
            time.sleep(1)


threading.Thread(target=year_worker, daemon=True).start()
all_last, all_sent, all_sent_at = 0, None, 0


# ---------- TV logos for the dashboard: YouTube channel pictures and show logos (RedZone, SportsCenter, PTI...) ----------
# A web page can't read YouTube or Wikipedia pages (they block it), so the hub fetches them and shares the picture links
# with Home Assistant as sensor.tv_logos. Keys must match the dashboard: "yt:<channel, no spaces, lowercase>" / "wp:<Wikipedia page>".
LOGOS_FILE = os.path.join(HOME, "logos1.json")
try:
    logos = json.load(open(LOGOS_FILE))
except Exception:
    logos = {}
PROG = [(r"red\s*zone", "NFL_RedZone"), (r"sportscenter", "SportsCenter"), (r"pardon the interruption|\bPTI\b", "Pardon_the_Interruption"),
        (r"around the horn", "Around_the_Horn"), (r"college gameday", "College_GameDay_(football_TV_program)"), (r"inside the nba", "Inside_the_NBA"),
        (r"first take", "First_Take_(talk_show)"), (r"good morning football", "Good_Morning_Football"), (r"\bnfl live\b", "NFL_Live"),
        (r"sunday night football", "NBC_Sunday_Night_Football"), (r"monday night football", "Monday_Night_Football"),
        (r"thursday night football", "Thursday_Night_Football"), (r"jimmy kimmel", "Jimmy_Kimmel_Live!"), (r"\bnfl network\b", "NFL_Network"),
        (r"\bformula 1\b|\bf1\b", "Formula_One")]
BROWSER = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
           "Accept-Language": "en-US,en;q=0.9", "Cookie": "CONSENT=YES+1; SOCS=CAI"}


def page(url):
    with urllib.request.urlopen(urllib.request.Request(url, headers=BROWSER), timeout=20) as r:
        return r.read().decode("utf-8", "replace")


def yt_logo(channel):
    name = re.sub(r"\s+", "", channel)
    try:   # the channel's own page: its picture is the og:image
        m = re.search(r'<meta property="og:image" content="([^"]+)"', page("https://www.youtube.com/@" + urllib.parse.quote(name)))
        if m and "yt3." in m.group(1):
            return m.group(1)
    except Exception:
        pass
    try:   # otherwise the first channel in a YouTube search for the name
        h = page("https://www.youtube.com/results?" + urllib.parse.urlencode({"search_query": channel, "sp": "EgIQAg%3D%3D"}))
        m = re.search(r'"channelRenderer".*?"thumbnails":\[\{"url":"([^"]+)"', h)
        if m:
            u = m.group(1)
            return ("https:" + u) if u.startswith("//") else u
    except Exception:
        pass
    return ""


def wp_logo(title):
    try:
        h = page("https://en.wikipedia.org/wiki/" + urllib.parse.quote(title))
        m = re.search(r'class="infobox[^"]*".*?<img[^>]+src="([^"]+)"', h, re.S)
        if m:
            u = m.group(1)
            return ("https:" + u) if u.startswith("//") else u
    except Exception:
        pass
    return ""


def logo_worker():
    sent = None
    while True:
        try:
            want = set()
            for e in ha("states") or []:
                a = e.get("attributes", {})
                if not e.get("entity_id", "").startswith("media_player.") or e.get("state") not in ("playing", "paused") or not a.get("app_id"):
                    continue
                title, artist, app = a.get("media_title") or "", a.get("media_artist") or "", a.get("app_name") or ""
                for rx, pg in PROG:
                    if re.search(rx, title, re.I):
                        want.add(("wp:" + pg, pg))
                        break
                else:
                    if app.lower() == "youtube" and artist:
                        want.add(("yt:" + re.sub(r"\s+", "", artist).lower(), artist))
            for k, name in want:
                if k in logos and (logos[k] or time.time() - logos.get("@" + k, 0) < 86400):
                    continue   # known (a miss is retried once a day)
                u = yt_logo(name) if k.startswith("yt:") else wp_logo(name)
                logos[k], logos["@" + k] = u, time.time()
                log("logo", k, "->", u or "none found")
                try:
                    json.dump(logos, open(LOGOS_FILE, "w"))
                except Exception:
                    pass
            out = {k: v for k, v in logos.items() if not k.startswith("@") and v}
            if out != sent:
                ha("states/sensor.tv_logos", {"state": str(len(out)), "attributes": {"logos": out, "friendly_name": "TV logos"}})
                sent = out
        except Exception as x:
            log("logo error:", x)
        time.sleep(10)


threading.Thread(target=logo_worker, daemon=True).start()


# ---------- SiriusXM channel guide for the dashboard's channel search: number, name, music type, description ----------
# Published once a day to Home Assistant as sensor.sxm_stations (list in the "stations" attribute).
SXM_GUIDE = {}      # channel number -> {"name", "deeplink", "uid"}


def pick(d, *names):
    for n in names:
        v = d.get(n)
        if isinstance(v, dict):
            v = v.get("name") or v.get("title")
        if isinstance(v, list):
            v = ", ".join(str(x.get("name", x)) if isinstance(x, dict) else str(x) for x in v)
        if v not in (None, ""):
            return str(v)
    return ""


def stations_worker():
    while True:
        wait = 86400
        try:
            d = call("https://xmplaylist.com/api/station")
            lst = d if isinstance(d, list) else (d.get("results") or d.get("stations") or [])
            out = []
            for st in lst:
                num = pick(st, "number", "channelNumber", "channel")
                name = re.sub(r"^The\s+", "", pick(st, "name", "title"))
                if not num or not name:
                    continue
                SXM_GUIDE[num] = {"name": name, "deeplink": pick(st, "deeplink"), "uid": pick(st, "id")}   # for tap-to-play
                desc = pick(st, "shortDescription", "description", "longDescription", "summary")
                more = pick(st, "longDescription")   # usually names the artists the channel plays: searched, not shown
                out.append({"n": num, "name": name, "genre": pick(st, "genre", "category", "genres", "type"),
                            "desc": desc[:160], "more": more[:400] if more != desc else "", "id": pick(st, "deeplink", "id", "channelId")})
            if out:
                out.sort(key=lambda x: int(re.sub(r"\D", "", x["n"]) or 9999))
                keys = sorted(lst[0].keys()) if lst and isinstance(lst[0], dict) else []
                ha("states/sensor.sxm_stations", {"state": str(len(out)),
                   "attributes": {"stations": out, "fields": keys, "friendly_name": "SiriusXM channel guide"}})
                log("channel guide:", len(out), "channels; fields", keys)
            else:
                wait = 1800
        except Exception as x:
            log("channel guide error:", x)
            wait = 1800
        time.sleep(wait)


threading.Thread(target=stations_worker, daemon=True).start()


# ---------- News: headlines from trusted outlets for the dashboard's newspaper page ----------
# Every 15 minutes: read each outlet's RSS feed, sort stories into sections, fold together stories that several
# outlets wrote about the same event (keeping the newest, fullest one and listing the rest), and publish it all as
# sensor.news_digest. Team and F1 stories also come from Google News searches, kept only from the trusted outlets.
NEWS_FEEDS = [   # (section, outlet, feed)
    ("top", "CBS News", "https://www.cbsnews.com/latest/rss/main"),
    ("top", "ABC News", "https://abcnews.go.com/abcnews/topstories"),
    ("top", "NPR", "https://feeds.npr.org/1001/rss.xml"),
    ("top", "CNN", "http://rss.cnn.com/rss/cnn_topstories.rss"),
    ("us", "Politico", "https://rss.politico.com/politics-news.xml"),
    ("us", "CBS News", "https://www.cbsnews.com/latest/rss/us"),
    ("us", "ABC News", "https://abcnews.go.com/abcnews/usheadlines"),
    ("top", "CBS News", "https://www.cbsnews.com/latest/rss/world"),
    ("top", "ABC News", "https://abcnews.go.com/abcnews/internationalheadlines"),
    ("top", "NPR", "https://feeds.npr.org/1004/rss.xml"),
    ("sports", "ESPN", "https://www.espn.com/espn/rss/news"),
    ("sports", "CBS Sports", "https://www.cbssports.com/rss/headlines/"),
    ("miami", "ESPN", "https://www.espn.com/espn/rss/nba/news"),
    ("miami", "ESPN", "https://www.espn.com/espn/rss/nfl/news"),
    ("miami", "ESPN", "https://www.espn.com/espn/rss/ncf/news"),
    ("f1", "Formula 1", "https://www.formula1.com/content/fom-website/en/latest/all.xml"),
    ("f1", "Autosport", "https://www.autosport.com/rss/f1/news/"),
    ("ent", "CBS News", "https://www.cbsnews.com/latest/rss/entertainment"),
    ("ent", "ABC News", "https://abcnews.go.com/abcnews/entertainmentheadlines"),
    ("ent", "Variety", "https://variety.com/feed/"),
    ("ent", "The Hollywood Reporter", "https://www.hollywoodreporter.com/feed/"),
    ("ent", "NPR", "https://feeds.npr.org/1008/rss.xml"),
    # Good news comes from these outlets' science and health desks (plus their uplifting stories elsewhere), never shown as a tab of their own
    ("goodpool", "NPR", "https://feeds.npr.org/1007/rss.xml"),
    ("goodpool", "NPR", "https://feeds.npr.org/1128/rss.xml"),
    ("goodpool", "CBS News", "https://www.cbsnews.com/latest/rss/science"),
    ("goodpool", "CBS News", "https://www.cbsnews.com/latest/rss/healthwatch"),
    ("goodpool", "CBS News", "https://www.cbsnews.com/latest/rss/technology"),
    ("goodpool", "ABC News", "https://abcnews.go.com/abcnews/healthheadlines"),
    ("gear", "Uncrate", "scrape:https://uncrate.com/"),   # no working feed: the hub reads the homepage itself
    ("gear", "Engadget", "https://www.engadget.com/rss.xml"),
    ("gear", "HiConsumption", "https://hiconsumption.com/feed/"),
    ("cars", "Road & Track", "https://www.roadandtrack.com/rss/all.xml/"),
    ("cars", "Car and Driver", "https://www.caranddriver.com/rss/all.xml/"),
    ("cars", "Hagerty", "https://www.hagerty.com/media/feed/"),
    ("cars", "Petrolicious", "https://petrolicious.com/blogs/articles.atom"),
    ("cars", "Flatsixes", "https://flatsixes.com/feed/"),
]
NEWS_MAG = ("gear", "cars")
# Good news switch on the dashboard: stories that read as hard news are flagged "neg" and hidden while it's on
NEWS_NEG = re.compile(r"\b(kill(s|ed|ing)?|dead|deaths?|dies|died|dying|shoot(ing|ings|er)?|shot|murder\w*|homicide|stab\w*|war|wars|attack\w*|strikes?|airstrikes?|bomb\w*|missiles?|invasion|troops|military|terror\w*|hostages?|crash(es|ed)?|disaster\w*|flood\w*|wildfires?|earthquake|hurricane|tornado|storm|evacuat\w*|crime|criminal|arrest\w*|charged|indict\w*|trial|convicted|sentenced|prison|jail|lawsuits?|sued|sues|fraud|scandal|abuse\w*|assault\w*|police|protests?|riots?|trump|biden|vance|harris|congress|senate|white house|election|republicans?|democrats?|gop|tariffs?|recession|layoffs?|inflation|shutdown|outbreak|virus|pandemic|cancer|overdose|lawmakers|immigration|deport\w*|cuba|russia|ukraine|israel|gaza|iran|china)\b", re.I)
# Good news: a story needs one of these (a positive angle) and none of the hard-news or sad-story words
NEWS_POS = re.compile(r"\b(rescu\w*|saved?|saves|reunit\w*|found safe|surviv\w*|recover(s|ed|ing|y)?|heals?|healed|donat\w*|volunteer\w*|gives? back|pays? off|surprise[sd]?|good samaritan|rall(y|ies|ied)|fundrais\w*|kindness|generous|breakthrough|discover\w*|first[- ]ever|cures?|cured|new treatment|restor\w*|walks? again|sight|telescope|launch(es|ed)?|lands|landed|new species|fossils?|solar|clean energy|record[- ]breaking|record|wildlife|endangered|rebound\w*|conservation|reefs?|adopt\w*|sanctuary|newborn|baby (animal|elephant|giraffe|panda|gorilla|otter)|zoo|wins?|won|award\w*|graduat\w*|oldest|youngest|comeback|milestone|celebrat\w*|100th|birthday|reopen\w*|festival|museum|scholarships?|honou?red|hero|heroes|inspir\w*|joy|smiles?|heartwarming|uplifting|dream|thriv\w*|hope|hopeful)\b", re.I)
NEWS_SAD = re.compile(r"\b(despite|amid|tragedy|tragic|mourn\w*|funeral|after the death|victims?|injur\w*|missing|grief|grieving|suicide|dies|loss|lost his|lost her|struggl\w*|warning|threat\w*|danger\w*|fear\w*|risk|concern\w*|cuts?|ban|banned)\b", re.I)
NEWS_VOTES_FILE = os.path.join(HOME, "news_votes.json")   # thumbs up/down from the dashboard; the hub learns from them
NEWS_KICK = threading.Event()


def news_votes():
    try:
        with open(NEWS_VOTES_FILE) as f:
            return json.load(f)
    except Exception:
        return {}


def news_votes_save(v):
    with open(NEWS_VOTES_FILE, "w") as f:
        json.dump(v, f)


def news_learned():
    """Word and outlet weights from the votes: each thumbs up adds 1 to the words in its headline and its outlet, each thumbs down takes 1 off."""
    words, outlets = {}, {}
    for v in news_votes().values():
        for w in news_words(v.get("t", "")):
            words[w] = words.get(w, 0) + v["v"]
        if v.get("src"):
            outlets[v["src"]] = outlets.get(v["src"], 0) + v["v"]
    return words, outlets


def news_score(st, words, outlets):
    ws = [words[w] for w in news_words(st["t"]) if w in words]
    sc = (sum(ws) / max(3, len(news_words(st["t"])))) * 2 + outlets.get(st["src"], 0) * 0.15
    # several thumbs down on the same kind of story, with nothing liked about it: it stops showing up
    hide = (any(x <= -3 for x in ws) and not any(x >= 2 for x in ws)) or outlets.get(st["src"], 0) <= -6
    return sc, hide   # picture-led magazine tabs: older stories allowed, every story gets a photo if its page has one
NEWS_SEARCH = [   # (section, Bing News search) — only trusted outlets are kept; Bing links go straight to the article
    ("miami", '"Miami Heat"'), ("miami", '"Miami Dolphins"'), ("miami", '"Miami Hurricanes" football'), ("miami", '"Miami Hurricanes"'),
    ("miami", '"Miami Marlins"'), ("miami", '"Miami Grand Prix"'),
    ("f1", '"Formula 1"'),
]
NEWS_TRUSTED = ["AP News", "Associated Press", "Reuters", "CBS News", "CBS Sports", "ABC News", "NBC News", "CNN", "Politico",
                "NPR", "ESPN", "The Athletic", "New York Times", "Washington Post", "Wall Street Journal", "BBC", "Bloomberg",
                "USA Today", "Miami Herald", "Sun Sentinel", "NFL.com", "NBA.com", "Formula 1", "Autosport", "The Race",
                "Sky Sports", "Variety", "The Hollywood Reporter", "Entertainment Weekly", "Axios", "PBS"]
# Miami teams tab: Heat, Dolphins, Hurricanes, Marlins and the Miami Grand Prix (not the Panthers)
NEWS_MIA_FULL = re.compile(r"\bmiami (heat|dolphins|hurricanes|marlins|grand prix|gp)\b|\b(miami|hard rock) (international )?autodrome\b", re.I)
NEWS_MIA_NICK = re.compile(r"\b(dolphins|hurricanes|canes|marlins|spoelstra|herro|adebayo|tagovailoa|mcdaniel|cristobal|mensah|loandepot|kaseya center)\b|\btua\b|\bheat\b(?! wave| index| advisory| warning)", re.I)
NEWS_SPORTWORD = re.compile(r"\b(nba|nfl|mlb|ncaa|acc|cfp|college football|basketball|football|baseball|playoffs?|bowl|game|season|coach|quarterback|qb|win|wins|beat|loss|lose|draft|trade|roster|injur\w*|score[sd]?|recap|grand prix|f1|formula 1|race)\b", re.I)


def news_is_miami(st, sporty=False):
    t = st["t"] + " " + st["s"]
    if re.search(r"\bpanthers\b", t, re.I) and not NEWS_MIA_FULL.search(t) and not re.search(r"\b(heat|dolphins|hurricanes|marlins)\b", t, re.I):
        return False
    if NEWS_MIA_FULL.search(t):
        return True
    if NEWS_MIA_NICK.search(st["t"]) and (sporty or NEWS_SPORTWORD.search(t)):
        return True
    return bool(re.search(r"\bmiami\b", st["t"], re.I) and NEWS_SPORTWORD.search(t))
NEWS_STOP = set("a an the and or of to in on for at by with from as is are was were be been it its this that these those "
                "after before over into about up out new says say said will can could would just more than amid".split())
NEWS_SEEN_IMG = {}
# a regular Safari name: some sites (Uncrate, HiConsumption) turn away unknown readers
NEWS_UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15"
# clips, highlight reels and listing pages aren't articles
NEWS_JUNK = re.compile(r"\b(highlights?|full game|game recap video|condensed game|live stream|livestream|watch live|photos?:|gallery|podcast|newsletter|quiz)\b", re.I)


def news_text(e, *names):
    for n in names:
        for c in e:
            if xml_tag(c) == n and (c.text or "").strip():
                return html.unescape(re.sub(r"<[^>]+>", " ", c.text)).strip()
    return ""


def news_img(e):
    for c in e.iter():
        t = xml_tag(c)
        if t == "Image" and (c.text or "").startswith("http"):   # Bing News
            return c.text.strip()
        if t in ("thumbnail", "content") and c.get("url") and not str(c.get("medium", "image")).startswith("video"):
            return c.get("url")
        if t == "enclosure" and (c.get("type") or "").startswith("image") and c.get("url"):
            return c.get("url")
    m = re.search(r'<img[^>]+src="([^"]+)"', "".join(c.text or "" for c in e if xml_tag(c) in ("description", "encoded")))
    return m.group(1) if m else ""


def news_when(s):
    import email.utils, datetime
    s = (s or "").strip()
    if not s:
        return 0
    try:
        return int(email.utils.parsedate_to_datetime(s).timestamp())
    except Exception:
        pass
    try:
        return int(datetime.datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp())
    except Exception:
        return 0


def news_feed(url):
    r = urllib.request.Request(url, headers={"User-Agent": NEWS_UA, "Accept": "application/rss+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(r, timeout=15) as resp:
        root = ET.fromstring(resp.read())
    items = [e for e in root.iter() if xml_tag(e) in ("item", "entry")]
    out = []
    for e in items[:40]:
        title = news_text(e, "title")
        link = news_text(e, "link") or next((c.get("href") for c in e if xml_tag(c) == "link" and c.get("href")), "")
        if not title or not link:
            continue
        # video-only stories, highlight reels and listing pages: the reader can't show them, so they're left out
        if re.search(r"/(video|videos|live-video|watch|highlights|gallery|photos|podcasts?)/", link, re.I) or re.match(r"(watch|video|listen)\b\s*[:|-]", title, re.I) \
                or NEWS_JUNK.search(title) or "news.google.com" in link:
            continue
        # Bing News wraps the real address in its own click link: keep only the article's address
        if "bing.com/news/apiclick" in link:
            link = (urllib.parse.parse_qs(urllib.parse.urlparse(link).query).get("url") or [link])[0]
        src = news_text(e, "source", "Source")
        out.append({"t": title, "s": news_text(e, "description", "summary")[:260], "url": link, "src": src,
                    "at": news_when(news_text(e, "pubDate", "published", "updated", "date")), "img": news_img(e)})
    return out


import html.parser
NEWS_SEEN_AT = {}   # scraped posts have no dates: the first time the hub saw each one stands in


class ScrapeParser(html.parser.HTMLParser):
    """A site's homepage: each link with its headline text and any photo inside it (lazy-loaded photos included)."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links, self.cur, self.head = [], None, 0

    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag == "h1":   # post titles are the main headlines; categories sit in smaller ones
            self.head += 1
        elif tag == "a" and a.get("href"):
            self.cur = {"href": a["href"], "text": "", "img": "", "alt": "", "head": self.head > 0}
            self.links.append(self.cur)
        elif tag in ("img", "source") and self.cur is not None:
            for k in ("data-src", "data-lazy-src", "data-original", "data-srcset", "srcset", "src"):
                v = (a.get(k) or "").split(",")[0].split(" ")[0]
                if v and not v.startswith("data:") and "vig-gray" not in v and "placeholder" not in v:
                    self.cur["img"] = self.cur["img"] or v
                    break
            self.cur["alt"] = self.cur["alt"] or a.get("alt") or a.get("title") or ""

    def handle_endtag(self, tag):
        if tag == "h1":
            self.head = max(0, self.head - 1)
        elif tag == "a":
            self.cur = None

    def handle_data(self, d):
        if self.cur is not None:
            self.cur["text"] += d


def news_scrape(url):
    r = urllib.request.Request(url, headers={"User-Agent": NEWS_UA, "Accept": "text/html"})
    with urllib.request.urlopen(r, timeout=15) as resp:
        page = resp.read().decode("utf-8", "ignore")
    p = ScrapeParser()
    p.feed(page)
    host = urllib.parse.urlparse(url).netloc
    posts, order = {}, []
    for l in p.links:
        u = urllib.parse.urljoin(url, l["href"]).split("#")[0]
        pu = urllib.parse.urlparse(u)
        # a post is a one-level page on the site itself (not a category, the shop or an ad)
        if pu.netloc != host or pu.path.count("/") != 2 or len(pu.path) < 12:
            continue
        x = posts.get(u)
        if not x:
            x = posts[u] = {"t": "", "img": "", "head": False}
            order.append(u)
        t = " ".join(l["text"].split())
        if l["head"] and t:
            x["t"], x["head"] = t, True
        elif not x["t"] and l["alt"]:
            x["t"] = l["alt"].strip()
        if l["img"]:
            x["img"] = x["img"] or urllib.parse.urljoin(url, l["img"])
    now = int(time.time())
    out = []
    for i, u in enumerate(order):
        x = posts[u]
        if not x["head"] or not x["t"]:   # only links that have a headline: real posts
            continue
        at = NEWS_SEEN_AT.setdefault(u, now - i * 60)   # keeps the homepage's order on the first visit
        out.append({"t": html.unescape(x["t"]), "s": "", "url": u, "src": "", "at": at, "img": x["img"]})
    if len(NEWS_SEEN_AT) > 2000:
        NEWS_SEEN_AT.clear()
    return out[:30]


def news_words(t):
    return {w for w in re.findall(r"[a-z0-9']+", t.lower()) if len(w) > 2 and w not in NEWS_STOP}


def news_same(a, b):
    if not a or not b:
        return False
    common = len(a & b)
    return common >= 4 or common / min(len(a), len(b)) >= 0.5


def news_og_image(url):
    if url in NEWS_SEEN_IMG:
        return NEWS_SEEN_IMG[url]
    img = ""
    try:
        r = urllib.request.Request(url, headers={"User-Agent": NEWS_UA})
        with urllib.request.urlopen(r, timeout=10) as resp:
            head = resp.read(200000).decode("utf-8", "ignore")
        m = re.search(r'<meta[^>]+property=["\']og:image["\'][^>]+content=["\']([^"\']+)', head) or \
            re.search(r'<meta[^>]+content=["\']([^"\']+)["\'][^>]+property=["\']og:image', head)
        img = html.unescape(m.group(1)) if m else ""
    except Exception:
        pass
    NEWS_SEEN_IMG[url] = img
    return img


def news_build():
    now = int(time.time())
    raw = {}   # section -> stories
    def grab(sec, outlet, url, trusted_only=False):
        try:
            for st in (news_scrape(url[7:]) if url.startswith("scrape:") else news_feed(url)):
                if trusted_only:   # Bing News: outlet in <News:Source>
                    name = st["src"]
                    if not any(name.lower().startswith(t.lower()) for t in NEWS_TRUSTED):
                        continue
                else:
                    st["src"] = outlet
                if sec == "miami" and not news_is_miami(st, sporty=True):
                    continue
                if st["at"] and now - st["at"] > (5 if sec in NEWS_MAG else 4 if sec == "goodpool" else 3 if sec in ("miami", "f1") else 1.5) * 86400:
                    continue
                raw.setdefault(sec, []).append(st)
        except Exception as x:
            log("news feed error:", outlet, url[:60], x)
    jobs = [(s, o, u, False) for s, o, u in NEWS_FEEDS] + \
           [(s, "", "https://www.bing.com/news/search?" + urllib.parse.urlencode({"q": q, "format": "rss", "setlang": "en-US", "cc": "US"}), True)
            for s, q in NEWS_SEARCH]
    with concurrent.futures.ThreadPoolExecutor(8) as ex:
        list(ex.map(lambda j: grab(*j), jobs))
    # Miami stories that came in through other desks (Sports, Top stories, Formula 1) also show under Miami teams
    have = {x["url"] for x in raw.get("miami", [])}
    for sec in ("sports", "top", "us", "f1"):
        for st in raw.get(sec, []):
            if st["url"] not in have and news_is_miami(st, sporty=sec in ("sports", "f1")):
                have.add(st["url"])
                raw.setdefault("miami", []).append(dict(st))
    # Good news: science/health desk stories with nothing hard or sad in them, and other desks' stories that also have a clear positive angle
    good = []
    for sec, lst in raw.items():
        if sec in NEWS_MAG or sec in ("miami", "f1"):
            continue
        for st in lst:
            txt = st["t"] + " " + st["s"]
            if st["src"] == "Politico" or NEWS_NEG.search(txt) or NEWS_SAD.search(txt):
                continue
            if sec == "goodpool" or NEWS_POS.search(st["t"]):
                good.append(dict(st))
    raw["good"] = good
    sections, used = {}, []
    for sec in ("top", "us", "miami", "f1", "sports", "ent", "good") + NEWS_MAG:
        groups = []
        for st in sorted(raw.get(sec, []), key=lambda x: -x["at"]):
            w = news_words(st["t"])
            g = next((g for g in groups if news_same(g["w"], w)), None)
            if g:
                g["all"].append(st)
            else:
                groups.append({"w": w, "all": [st]})
        out = []
        lw, lo = news_learned()
        for g in groups:
            # the lead of each group: the newest story, unless an older one tells more (a longer summary)
            best = max(g["all"], key=lambda x: (len(x["s"]) > 80, x["at"]))
            seen_src = {best["src"]}
            more = []
            for o in g["all"]:
                if o is not best and o["src"] not in seen_src:
                    seen_src.add(o["src"])
                    more.append({"src": o["src"], "url": o["url"], "t": o["t"]})
            img = best["img"] or next((o["img"] for o in g["all"] if o["img"]), "")
            # a story already shown in an earlier section isn't repeated (Top stories wins)
            if sec not in NEWS_MAG and sec != "good" and any(news_same(g["w"], u) for u in used):
                continue
            sc, hide = news_score(best, lw, lo)
            if hide:
                continue
            item = {"t": best["t"], "s": best["s"], "src": best["src"], "url": best["url"], "at": best["at"] or now,
                    "img": img, "more": more[:6], "n": len(g["all"]), "sc": round(sc, 2)}
            if sec != "good" and NEWS_NEG.search(best["t"] + " " + best["s"]):
                item["neg"] = 1
            out.append(item)
        # stories covered by more outlets rise; within that, newest first
        if sec in NEWS_MAG or sec == "good":   # magazine tabs (and Good news): the sites take turns (a busy site like Engadget can't fill the tab), newest first within each
            by = {}
            for x in sorted(out, key=lambda x: -x["at"]):
                by.setdefault(x["src"], []).append(x)
            mixed = []
            while any(by.values()):
                rnd = [v.pop(0) for v in by.values() if v]
                mixed += sorted(rnd, key=lambda x: -x["at"])
            out = mixed
            log("news:", sec, ", ".join("%s %d" % (k, sum(1 for x in raw.get(sec, []) if x["src"] == k)) for k in sorted({x["src"] for x in raw.get(sec, [])})) or "no stories")
        else:
            out.sort(key=lambda x: (-(min(x["n"], 4) + x["sc"] * 1.5), -x["at"]))   # more outlets, and more like what he's liked, rise
        out = out[:30 if sec in NEWS_MAG else 20 if sec == "top" else 12]   # Gear/Cars: room for several stories from each site (the dashboard picks a site)
        if sec != "miami":   # Miami stories still show in Sports / Formula 1 too
            used += [news_words(x["t"]) for x in out]
        sections[sec] = out
    # the lead story, and every magazine story, gets a picture from its page if the feed had none
    # every listed story without a picture in its feed gets its page's main photo (remembered, so each page is read once)
    need = [x for v in sections.values() for x in v if not x["img"]]
    with concurrent.futures.ThreadPoolExecutor(6) as ex:
        for x, img in zip(need, ex.map(lambda x: news_og_image(x["url"]), need)):
            x["img"] = img
    if len(NEWS_SEEN_IMG) > 1500:
        NEWS_SEEN_IMG.clear()
    return sections


def news_reader_url():
    try:
        return "http://%s:%d/article" % (pap_lan_ip(), PAP_PORT)
    except Exception:   # still starting up
        return ""


def news_worker():
    while True:
        try:
            sec = news_build()
            total = sum(len(v) for v in sec.values())
            if total:
                outlets = sorted({s["src"] for v in sec.values() for s in v})
                ha("states/sensor.news_digest", {"state": str(total), "attributes": {
                    "sections": sec, "outlets": outlets, "updated": int(time.time()), "prefs": news_prefs(),
                    "reader": news_reader_url(), "friendly_name": "News digest"}})
                log("news:", total, "stories from", len(outlets), "outlets")
        except Exception as x:
            log("news error:", x)
        NEWS_KICK.wait(900)
        NEWS_KICK.clear()


def news_prefs():
    """What the dashboard's "Your picks" page shows, and each voted story's thumb."""
    words, outlets = news_learned()
    top = lambda d, sign: [[k, v] for k, v in sorted(d.items(), key=lambda kv: -sign * kv[1]) if v * sign >= 2][:14]
    votes = news_votes()
    recent = dict(sorted(votes.items(), key=lambda kv: -kv[1].get("at", 0))[:400])
    return {"likes": top(words, 1), "skips": top(words, -1), "outlets_like": top(outlets, 1), "outlets_skip": top(outlets, -1),
            "votes": {u: v["v"] for u, v in recent.items()}, "count": len(votes)}


threading.Thread(target=news_worker, daemon=True).start()



# ---------- tap-to-play for any SiriusXM channel, and saving one to Sonos favorites (the dashboard's channel search) ----------
# The dashboard leaves a request in sensor.dash_sxm_request; the answer goes back in sensor.sxm_player.
# The account details each channel needs are copied from a SiriusXM channel already in the Sonos favorites.
SXM_FMT_FILE = os.path.join(HOME, "sxm_format.json")   # which address style worked last, tried first next time
UUID_RE = r"[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}"
sonos_ips = []


def xml_tag(e):
    return e.tag.split("}")[-1]


def esc_xml(t):
    return html.escape(str(t), quote=True)


def sonos_soap(ip, path, service, action, args=()):
    body = ('<?xml version="1.0"?><s:Envelope xmlns:s="http://schemas.xmlsoap.org/soap/envelope/" '
            's:encodingStyle="http://schemas.xmlsoap.org/soap/encoding/"><s:Body>'
            '<u:%s xmlns:u="urn:schemas-upnp-org:service:%s:1">%s</u:%s></s:Body></s:Envelope>'
            % (action, service, "".join("<%s>%s</%s>" % (k, esc_xml(v), k) for k, v in args), action))
    r = urllib.request.Request("http://%s:1400%s" % (ip, path), data=body.encode(), headers={
        "Content-Type": 'text/xml; charset="utf-8"',
        "SOAPACTION": '"urn:schemas-upnp-org:service:%s:1#%s"' % (service, action)})
    with urllib.request.urlopen(r, timeout=10) as resp:
        root = ET.fromstring(resp.read())
    return {xml_tag(e): e.text or "" for e in root.iter()}


def av(ip, action, *args):
    return sonos_soap(ip, "/MediaRenderer/AVTransport/Control", "AVTransport", action, (("InstanceID", 0),) + args)


def sonos_find():   # every Sonos speaker on the home network
    def up(ip):
        try:
            socket.create_connection((ip, 1400), 0.7).close()
            return ip
        except OSError:
            return None
    with concurrent.futures.ThreadPoolExecutor(128) as ex:
        return [i for i in ex.map(up, ["192.168.%d.%d" % (a, b) for a in range(68, 72) for b in range(1, 255)]) if i]


def sonos_leader(uid, name):   # address of the speaker leading the group that this room is in
    global sonos_ips
    for fresh in (False, True):
        if fresh or not sonos_ips:
            sonos_ips = sonos_find()
        for ip in sonos_ips:
            try:
                z = sonos_soap(ip, "/ZoneGroupTopology/Control", "ZoneGroupTopology", "GetZoneGroupState")
                root = ET.fromstring(z.get("ZoneGroupState") or "<x/>")
            except Exception:
                continue
            for by_name in (False, True):
                for g in root.iter():
                    if xml_tag(g) != "ZoneGroup":
                        continue
                    mem = [m for m in g.iter() if xml_tag(m) in ("ZoneGroupMember", "Satellite")]
                    if any((m.get("ZoneName", "").lower() == name.lower()) if by_name else (m.get("UUID") == uid) for m in mem if uid or by_name):
                        for m in mem:
                            if m.get("UUID") == g.get("Coordinator"):
                                return urllib.parse.urlparse(m.get("Location")).hostname
                if uid:
                    break   # a known speaker is only ever matched by its own ID
    return None


def sxm_favorites(ip):
    r = sonos_soap(ip, "/MediaServer/ContentDirectory/Control", "ContentDirectory", "Browse",
                   (("ObjectID", "FV:2"), ("BrowseFlag", "BrowseDirectChildren"), ("Filter", "*"),
                    ("StartingIndex", 0), ("RequestedCount", 500), ("SortCriteria", "")))
    out = []
    for it in ET.fromstring(r["Result"]):
        g = {xml_tag(e): e.text or "" for e in it}
        if "sid=37&" in g.get("res", ""):
            out.append({"title": g.get("title", ""), "uri": g["res"], "meta": g.get("resMD", "")})
    return out


def sxm_plain(t):   # "CH 17 - The Bridge" / "17 - The Bridge" -> "bridge"
    t = re.sub(r"^\s*(ch\s*)?\d+\s*[-\u2013\u2014:]\s*", "", t or "", flags=re.I)
    return re.sub(r"[^a-z0-9]", "", re.sub(r"^\s*the\s+", "", t.lower()))


def sxm_choices(num, name, favs):
    """Addresses to try for a channel, best first: [(style, address, details), ...]"""
    f = next((f for f in favs if sxm_plain(f["title"]) == sxm_plain(name)), None)
    out = [("favorite", f["uri"], f["meta"])] if f else []
    tpl = next((x for x in favs if "<desc" in x["meta"]), None)
    if not tpl:
        return out
    sn = (re.search(r"[?&]sn=(\d+)", tpl["uri"]) or [0, "0"])[1]
    desc = re.search(r"<desc[^>]*>([^<]*)</desc>", tpl["meta"])[1]
    g = SXM_GUIDE.get(str(num)) or {}
    link, uid = g.get("deeplink", ""), g.get("uid", "")
    # do the guide's IDs agree with the favorites whose real IDs we know?
    same = diff = 0
    byname = {sxm_plain(x["name"]): x["uid"].lower() for x in SXM_GUIDE.values()}
    for x in favs:
        real = re.search(UUID_RE, urllib.parse.unquote(x["uri"]))
        mine = byname.get(sxm_plain(x["title"]))
        if real and mine:
            same += real[0].lower() == mine
            diff += real[0].lower() != mine
    log("sxm IDs: guide agrees with", same, "favorites, differs on", diff)
    ids = []
    if re.fullmatch(UUID_RE, uid) and (same or not diff):
        if link:
            ids.append(("api", "Api:tune:liveAudio:%s:%s" % (link, uid), 288))
        ids.append(("linear", "channel-linear:" + uid, 8232))
    if link:
        ids.append(("short", "r:" + link, 288))
    try:
        best = json.load(open(SXM_FMT_FILE))["style"]
        ids.sort(key=lambda x: x[0] != best)
    except Exception:
        pass
    title = "CH %s - %s" % (num, name)
    for style, i, flags in ids:
        q = urllib.parse.quote(i, safe="").replace("%3A", "%3a")
        meta = ('<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
                'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
                '<item id="00090120%s" parentID="00090120" restricted="true"><dc:title>%s</dc:title>'
                '<upnp:class>object.item.audioItem.audioBroadcast</upnp:class>'
                '<desc id="cdudn" nameSpace="urn:schemas-rinconnetworks-com:metadata-1-0/">%s</desc></item></DIDL-Lite>'
                % (q, esc_xml(title), desc))
        out.append((style, "x-sonosapi-hls:%s?sid=37&flags=%d&sn=%s" % (q, flags, sn), meta))
    return out


def sxm_try(ip, uri, meta):   # start it, then make sure it's really playing
    try:
        av(ip, "SetAVTransportURI", ("CurrentURI", uri), ("CurrentURIMetaData", meta))
        av(ip, "Play", ("Speed", 1))
    except Exception as x:
        log("sxm:", x)
        return False
    good = 0
    for _ in range(12):
        time.sleep(0.7)
        st = av(ip, "GetTransportInfo").get("CurrentTransportState")
        good = good + 1 if st == "PLAYING" else 0
        if good == 2:   # twice in a row: not just a blip before an error
            return True
        if st in ("STOPPED", "NO_MEDIA_PRESENT") and _ > 2:
            return False
    return False


def sxm_play(ip, num, name):
    favs = sxm_favorites(ip)
    was, was_on = av(ip, "GetMediaInfo"), av(ip, "GetTransportInfo").get("CurrentTransportState") in ("PLAYING", "TRANSITIONING")
    for style, uri, meta in sxm_choices(num, name, favs):
        ok = sxm_try(ip, uri, meta)
        log("sxm play:", num, name, "|", style, "|", "playing" if ok else "no")
        if ok:
            if style != "favorite":
                json.dump({"style": style}, open(SXM_FMT_FILE, "w"))
            return {"uri": uri, "meta": meta}
    if was.get("CurrentURI"):   # nothing worked: put back what was on
        av(ip, "SetAVTransportURI", ("CurrentURI", was["CurrentURI"]), ("CurrentURIMetaData", was.get("CurrentURIMetaData", "")))
        if was_on:
            av(ip, "Play", ("Speed", 1))
    return None


def sxm_save(ip, num, name):
    if any(sxm_plain(f["title"]) == sxm_plain(name) for f in sxm_favorites(ip)):
        return True, "already"
    # only a channel that has been heard playing is saved, so a favorite never points nowhere
    now = av(ip, "GetMediaInfo")
    k = SXM_OK.get(str(num))
    on = re.search(r"<dc:title>([^<]*)", now.get("CurrentURIMetaData", ""))
    if not k and on and sxm_plain(html.unescape(on[1])) == sxm_plain(name):
        k = {"uri": now["CurrentURI"], "meta": now["CurrentURIMetaData"]}
    if not k:
        return False, "play"
    item = ('<DIDL-Lite xmlns:dc="http://purl.org/dc/elements/1.1/" xmlns:upnp="urn:schemas-upnp-org:metadata-1-0/upnp/" '
            'xmlns:r="urn:schemas-rinconnetworks-com:metadata-1-0/" xmlns="urn:schemas-upnp-org:metadata-1-0/DIDL-Lite/">'
            '<item><dc:title>%s</dc:title><upnp:class>object.itemobject.item.sonos-favorite</upnp:class><r:ordinal>0</r:ordinal>'
            '<res protocolInfo="sonos.com-http:*:application/x-mpegURL:*">%s</res><r:type>instantPlay</r:type>'
            '<r:description>SiriusXM</r:description><r:resMD>%s</r:resMD></item></DIDL-Lite>'
            % (esc_xml("CH %s - %s" % (num, name)), esc_xml(k["uri"]), esc_xml(k["meta"])))
    sonos_soap(ip, "/MediaServer/ContentDirectory/Control", "ContentDirectory", "CreateObject",
               (("ContainerID", "FV:2"), ("Elements", item)))
    time.sleep(1)
    return any(sxm_plain(f["title"]) == sxm_plain(name) for f in sxm_favorites(ip)), "saved"


SXM_OK = {}   # channels that have played: number -> address and details, for saving


def sxm_request(q):
    num, name = str(q.get("n", "")), str(q.get("name", ""))
    ip = sonos_leader(q.get("uid") or "", q.get("room") or "")
    if not ip:
        return False, "speaker"
    if q.get("op") == "save":
        return sxm_save(ip, num, name)
    r = sxm_play(ip, num, name)
    if r:
        SXM_OK[num] = r
    return bool(r), "playing" if r else "play"


def sxm_worker():
    seen, beat = None, 0
    while True:
        try:
            if time.time() - beat > 300:   # tells the dashboard this hub can do it (again after a Home Assistant restart)
                ha("states/sensor.sxm_player", {"state": "ready", "attributes": {"friendly_name": "SiriusXM player"}})
                beat = time.time()
            try:
                e = ha("states/sensor.dash_sxm_request")
            except urllib.error.HTTPError as x:
                if x.code != 404:
                    raise
                e = {"state": ""}
            rid = e.get("state")
            if seen is None:
                seen = rid   # a request from before the script started is old
            elif rid and rid != seen:
                seen = rid
                try:
                    ok, why = sxm_request(e.get("attributes") or {})
                except Exception as x:
                    log("sxm request error:", repr(x))
                    ok, why = False, "error"
                ha("states/sensor.sxm_player", {"state": "ready", "attributes": {
                    "friendly_name": "SiriusXM player", "id": rid, "ok": ok, "why": why}})
                beat = time.time()
        except Exception as x:
            log("sxm player:", x)
            time.sleep(5)
        time.sleep(1)


threading.Thread(target=sxm_worker, daemon=True).start()


# ---------- planes over the house -> sensor.overhead_aircraft (the dashboard's Overhead card and map) ----------
# Browsers can't read the free flight feeds directly (blocked cross-site), so the hub fetches them and hands them to Home Assistant.
HOUSE = (38.3450986, -120.7414597)
FEED_NM = 80          # about 92 miles around the house (the dashboard map shows more as you zoom out)
PLANES_EVERY = 15     # seconds between updates
# Free community feeds, taken in turns so none of them sees us more than every ~45 s. A feed that says
# "forbidden / too many requests" is rested for a while instead of being asked again.
FEEDS = [("adsb.lol", "https://api.adsb.lol/v2/point/{lat}/{lon}/{nm}"),
         ("airplanes.live", "https://api.airplanes.live/v2/point/{lat}/{lon}/{nm}"),
         ("adsb.fi", "https://opendata.adsb.fi/api/v2/lat/{lat}/lon/{lon}/dist/{nm}")]
rest_until = {}
routes = {}           # callsign -> route (or None), looked up once
routes_at = 0


def plane_routes(acs):
    global routes_at
    if time.time() - routes_at < 60 or time.time() < rest_until.get("routes", 0):
        return
    need = [a for a in acs if (a.get("flight") or "").strip() and (a.get("flight") or "").strip() not in routes and not (a.get("dbFlags", 0) & 1)][:20]
    if not need:
        return
    routes_at = time.time()
    for a in need:
        routes[a["flight"].strip()] = None
    try:
        r = call("https://api.adsb.lol/api/0/routeset", data={"planes": [{"callsign": a["flight"].strip(), "lat": a["lat"], "lng": a["lon"]} for a in need]}, method="POST") or []
        for x in r:
            ap = (x or {}).get("_airports") or []
            if x and x.get("callsign") and len(ap) >= 2 and x.get("plausible") != 0:
                routes[x["callsign"]] = {"codes": [p.get("iata") or p.get("icao") for p in ap], "names": [p.get("location") or p.get("name") for p in ap],
                                         "lat": [float(p.get("lat") or 0) for p in ap], "lon": [float(p.get("lon") or 0) for p in ap]}
    except Exception as x:
        for a in need:
            routes.pop(a["flight"].strip(), None)
        rest_until["routes"] = time.time() + 600
        log("routes error:", x)


# ---------- Flightradar24's live data (the same free feed its Home Assistant add-on reads): the true from/to of each flight ----------
# Around the house it only adds routes to the planes above. While the dashboard's big map is open, the dashboard tells the hub
# what's in its window (/planes/view) and the planes shown are just the ones inside that window, wherever it is (capped ~250 mi across).
FR_FEED = "https://data-cloud.flightradar24.com/zones/fcgi/feed.js?bounds={n:.3f},{s:.3f},{w:.3f},{e:.3f}&faa=1&satellite=1&mlat=1&flarm=1&adsb=1&gnd=0&air=1&vehicles=0&estimated=0&maxage=900&gliders=0&stats=0"
FR_UA = {"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Safari/605.1.15", "Accept": "application/json"}
FR_AP = {}            # IATA -> (name, lat, lon), from Flightradar24's airport list (loaded once a day)
FR_AP_AT = [0]
PLANE_VIEW = {"b": None, "t": 0}   # the map window the dashboard last reported


def fr_airports():
    if FR_AP and time.time() - FR_AP_AT[0] < 86400:
        return FR_AP
    if time.time() - FR_AP_AT[0] < 600:
        return FR_AP
    FR_AP_AT[0] = time.time()
    try:
        r = urllib.request.Request("https://www.flightradar24.com/_json/airports.php", headers=FR_UA)
        rows = json.loads(urllib.request.urlopen(r, timeout=20).read()).get("rows", [])
        for a in rows:
            if a.get("iata"):
                nm = re.sub(r"\s+(International|Intl|Regional|Municipal|County)?\s*Airport.*$", "", a.get("name", ""), flags=re.I).strip() or a.get("name", "")
                FR_AP[a["iata"]] = (nm, float(a.get("lat") or 0), float(a.get("lon") or 0))
    except Exception as x:
        log("fr24 airports:", x)
    return FR_AP


def fr_route(o, d):
    ap = fr_airports()
    if not o or not d or o not in ap or d not in ap:
        return None
    return {"codes": [o, d], "names": [ap[o][0], ap[d][0]], "lat": [ap[o][1], ap[d][1]], "lon": [ap[o][2], ap[d][2]], "fr": 1}


def fr_feed(n, s, w, e):
    """Planes in a box from Flightradar24, shaped like the ADS-B feeds' (hex, flight, lat, lon, alt_baro, gs...) plus 'rt'."""
    r = urllib.request.Request(FR_FEED.format(n=n, s=s, w=w, e=e), headers=FR_UA)
    j = json.loads(urllib.request.urlopen(r, timeout=15).read())
    out = []
    for k, v in j.items():
        if not isinstance(v, list) or len(v) < 17:
            continue
        b = {"hex": str(v[0] or "").lower() or k, "lat": v[1], "lon": v[2], "track": v[3], "alt_baro": v[4] or 0, "gs": v[5], "t": v[8], "r": v[9],
             "baro_rate": v[15], "flight": (v[16] or v[13] or "").strip(), "fr_id": k}
        if v[6]:
            b["squawk"] = v[6]
        rt = fr_route(v[11], v[12])
        if rt:
            b["rt"] = rt
        out.append({x: y for x, y in b.items() if y not in (None, "")})
    return out


def fr_box(lat, lon, mi):
    dl = mi / 69.0
    dn = mi / (69.0 * max(0.2, math.cos(math.radians(lat))))
    return lat + dl, lat - dl, lon - dn, lon + dn


fr_routes_at = [0]
fr_rest = [0]


def fr_add_routes(acs):
    """Around the house: give each ADS-B plane Flightradar24's route (every 45 s)."""
    if time.time() - fr_routes_at[0] < 45 or time.time() < fr_rest[0]:
        return
    fr_routes_at[0] = time.time()
    try:
        got = {p["flight"]: p["rt"] for p in fr_feed(*fr_box(HOUSE[0], HOUSE[1], FEED_NM * 1.15)) if p.get("rt") and p.get("flight")}
        for cs, rt in got.items():
            routes[cs] = rt
    except Exception as x:
        fr_rest[0] = time.time() + 300
        log("fr24 feed:", x)


def fetch_planes():
    global feed_i
    for k in range(len(FEEDS)):
        name, url = FEEDS[(feed_i + k) % len(FEEDS)]
        if time.time() < rest_until.get(name, 0):
            continue
        try:
            j = call(url.format(lat=HOUSE[0], lon=HOUSE[1], nm=FEED_NM))
            acs = j and (j.get("ac") if isinstance(j.get("ac"), list) else j.get("aircraft"))
            if isinstance(acs, list):
                feed_i = (feed_i + k + 1) % len(FEEDS)
                return acs, name
        except Exception as x:
            code = getattr(x, "code", 0)
            rest_until[name] = time.time() + (600 if code in (401, 403, 429) else 60)
            log("planes feed %s: %s (resting it %d min)" % (name, x, 10 if code in (401, 403, 429) else 1))
    return None, None


feed_i = 0


def planes_worker():
    keys = ("hex", "flight", "r", "t", "desc", "ownOp", "year", "lat", "lon", "alt_baro", "alt_geom", "gs", "track", "baro_rate", "geom_rate", "squawk", "category", "dbFlags", "seen_pos")
    while True:
        view = PLANE_VIEW["b"] if time.time() - PLANE_VIEW["t"] < 40 else None
        acs, src = None, None
        if view:   # the big map is open: only the planes inside its window
            try:
                acs, src = fr_feed(*view), "fr24-view"
            except Exception as x:
                log("fr24 view:", x)
        if acs is None:
            acs, src = fetch_planes()
        if acs is not None:
            acs = [a for a in acs if a.get("lat") is not None and a.get("lon") is not None]
            if src != "fr24-view":
                fr_add_routes(acs)
                plane_routes(acs)
            out = []
            for a in acs:
                b = {k: a[k] for k in keys if a.get(k) not in (None, "")}
                rt = a.get("rt") or routes.get((a.get("flight") or "").strip())
                if rt:
                    b["rt"] = rt
                out.append(b)
            try:
                ha("states/sensor.overhead_aircraft", {"state": str(len(out)), "attributes": {"ac": out, "at": int(time.time()), "src": src, "view": view, "friendly_name": "Overhead aircraft"}})
            except Exception as x:
                log("planes -> HA error:", x)
        for _ in range(PLANES_EVERY * 2):   # wake early when the map window moves
            time.sleep(0.5)
            if PLANE_VIEW.get("new"):
                PLANE_VIEW["new"] = False
                break


threading.Thread(target=planes_worker, daemon=True).start()


# Den Powernode sound settings (bass, treble, subwoofer...): read them every 20 s and publish sensor.den_audio
# so the dashboard's Den sound window shows the real values. The dashboard changes them straight on the Powernode.
POWERNODE = "192.168.68.87"


def den_audio_worker():
    last = None
    while True:
        try:
            x = urllib.request.urlopen("http://%s:11001/Settings?id=audio" % POWERNODE, timeout=6).read().decode("utf-8", "ignore")
            vals = dict(re.findall(r'<setting id="([\w-]+)"[^>]*?\svalue="([^"]*)"', x))
            if vals and vals != last:
                last = vals
                ha("states/sensor.den_audio", {"state": "ok", "attributes": dict(vals, friendly_name="Den sound", ip=POWERNODE)})
        except Exception as e:
            log("den audio:", e)
        time.sleep(20)


threading.Thread(target=den_audio_worker, daemon=True).start()


# ---------- Paprika (Stephanie's recipes, meal plan and grocery list), read-only ----------
# Paprika has no official API; this uses the same sync service the app uses. Her login lives in secrets.env
# (PAPRIKA_EMAIL / PAPRIKA_PASSWORD). The hub keeps a copy of the recipes (photos too) and serves it to the dashboard
# on port 8788; sensor.paprika tells the dashboard where. The only thing ever written to Paprika is a new recipe from the recipe grabber (Save to Paprika).
import gzip
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAP_API = "https://www.paprikaapp.com/api/"
PAP_PORT = 8788
PAP_DIR = os.path.join(HOME, "paprika")
PAP = {"recipes": {}, "list": [], "meals": [], "groceries": [], "cats": {}, "at": 0, "err": ""}
pap_tok = {"t": None}


def pap_read(r):
    with urllib.request.urlopen(r, timeout=30) as resp:
        t = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip" or t[:2] == b"\x1f\x8b":
            t = gzip.decompress(t)
        return json.loads(t) if t else None


def pap_login():
    body = urllib.parse.urlencode({"email": S["PAPRIKA_EMAIL"], "password": S["PAPRIKA_PASSWORD"]}).encode()
    r = urllib.request.Request(PAP_API + "v2/account/login/", data=body, headers={"User-Agent": "Paprika Recipe Manager 3/3.8.4 (Macintosh)", "Content-Type": "application/x-www-form-urlencoded"})
    pap_tok["t"] = (pap_read(r) or {}).get("result", {}).get("token")
    return pap_tok["t"]


def pap_get(path):
    # v2 with a login token; if that is refused, the older v1 with the same email/password
    for attempt in range(2):
        if not pap_tok["t"]:
            try:
                pap_login()
            except Exception as e:
                log("paprika login:", e)
        if pap_tok["t"]:
            try:
                r = urllib.request.Request(PAP_API + "v2/sync/" + path + "/", headers={"Authorization": "Bearer " + pap_tok["t"], "User-Agent": "Paprika Recipe Manager 3/3.8.4 (Macintosh)", "Accept-Encoding": "gzip"})
                return (pap_read(r) or {}).get("result")
            except urllib.error.HTTPError as e:
                if e.code in (401, 403) and attempt == 0:
                    pap_tok["t"] = None
                    continue
                raise
        break
    auth = base64.b64encode((S["PAPRIKA_EMAIL"] + ":" + S["PAPRIKA_PASSWORD"]).encode()).decode()
    r = urllib.request.Request(PAP_API + "v1/sync/" + path + "/", headers={"Authorization": "Basic " + auth, "User-Agent": "gus-dashboard/1.0", "Accept-Encoding": "gzip"})
    return (pap_read(r) or {}).get("result")


def pap_lan_ip():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.168.68.20", 80))
        return s.getsockname()[0]
    finally:
        s.close()


def pap_sync():
    os.makedirs(os.path.join(PAP_DIR, "photos"), exist_ok=True)
    cache_f = os.path.join(PAP_DIR, "recipes.json")
    if not PAP["recipes"] and os.path.exists(cache_f):
        try:
            PAP["recipes"] = json.load(open(cache_f))
        except Exception:
            PAP["recipes"] = {}
    try:
        PAP["cats"] = {c["uid"]: c.get("name", "") for c in (pap_get("categories") or [])}
    except Exception as e:
        log("paprika categories:", e)
    have, changed = PAP["recipes"], 0
    index = pap_get("recipes") or []
    alive = set()
    for it in index:
        uid, h = it.get("uid"), it.get("hash")
        alive.add(uid)
        if uid in have and have[uid].get("hash") == h:
            continue
        try:
            r = pap_get("recipe/" + uid) or {}
        except Exception as e:
            log("paprika recipe", uid, e)
            continue
        r["hash"] = h
        pic = r.get("photo_url") or r.get("image_url")
        r["has_photo"] = False
        if pic:
            try:
                data = urllib.request.urlopen(urllib.request.Request(pic, headers={"User-Agent": "Mozilla/5.0"}), timeout=30).read()
                open(os.path.join(PAP_DIR, "photos", uid + ".jpg"), "wb").write(data)
                r["has_photo"] = True
            except Exception as e:
                log("paprika photo", uid, e)
        r.pop("photo_url", None)
        r.pop("photo_data", None)
        have[uid] = r
        changed += 1
    for uid in list(have):
        if uid not in alive:
            have.pop(uid, None)
            changed += 1
    if changed:
        json.dump(have, open(cache_f, "w"))
        log("paprika: %d recipes (%d updated)" % (len(have), changed))
    PAP["list"] = sorted(({"uid": u, "name": r.get("name", ""), "cats": [PAP["cats"].get(c, "") for c in (r.get("categories") or []) if PAP["cats"].get(c)],
                           "time": r.get("total_time") or r.get("cook_time") or "", "photo": r.get("has_photo", False), "fav": bool(r.get("on_favorites")), "rating": r.get("rating") or 0}
                          for u, r in have.items() if not r.get("in_trash")), key=lambda x: x["name"].lower())
    today = time.strftime("%Y-%m-%d")
    meals = [m for m in (pap_get("meals") or []) if (m.get("date") or "")[:10] >= today]
    PAP["meals"] = sorted(({"date": m.get("date", "")[:10], "type": m.get("type", 0), "name": m.get("name") or (have.get(m.get("recipe_uid") or "", {}).get("name", "")), "uid": m.get("recipe_uid") or ""} for m in meals),
                          key=lambda m: (m["date"], m["type"]))[:40]
    PAP["groceries"] = [{"name": g.get("name", ""), "aisle": g.get("aisle") or "", "recipe": g.get("recipe") or ""} for g in (pap_get("groceries") or []) if not g.get("purchased")]
    PAP["at"], PAP["err"] = time.time(), ""


# ---------- News reader: pull an article's own text, photos and tables onto the dashboard's page ----------
# The dashboard asks http://<hub>:8788/article?url=...; the answer is the story as plain blocks
# (paragraphs, subheads, photos with captions, tables, lists), with the site's menus, ads and video left out.
from html.parser import HTMLParser

ART_CACHE = {}
ART_SKIP = {"script", "style", "noscript", "svg", "form", "button", "iframe", "nav", "footer", "header", "aside", "video", "audio", "select", "template"}
ART_VOID = {"img", "br", "hr", "meta", "link", "input", "source", "wbr", "col", "area", "base", "embed", "param", "track"}
ART_JUNK = re.compile(r"(^|[\s_-])(ad|ads|advert|promo|newsletter|related|recommend|share|social|comment|footer|nav|menu|subscribe|sidebar|outbrain|taboola|sponsor|sponsored|partner|partners|presented|author|authors|author-bio|bio|contributors|byline|byline-share|video-player|playlist|cookie|signup|paywall-promo|most-popular|trending)([\s_-]|$)", re.I)


class ArtNode:
    __slots__ = ("tag", "attrs", "kids", "text", "parent")

    def __init__(self, tag, attrs, parent):
        self.tag, self.attrs, self.kids, self.text, self.parent = tag, attrs, [], "", parent


class ArtParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.root = ArtNode("root", {}, None)
        self.cur = self.root
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        a = dict((k, v or "") for k, v in attrs)
        if self.skip:
            if tag not in ART_VOID:
                self.skip += 1
            return
        junk = ART_JUNK.search(a.get("class", "") + " " + a.get("id", "")) and tag in ("div", "section", "ul", "aside", "span")
        if tag in ART_SKIP or junk or a.get("aria-hidden") == "true" and tag != "img":
            if tag not in ART_VOID:
                self.skip = 1
            return
        n = ArtNode(tag, a, self.cur)
        self.cur.kids.append(n)
        if tag not in ART_VOID:
            self.cur = n

    def handle_endtag(self, tag):
        if self.skip:
            self.skip -= 1
            return
        n = self.cur
        while n is not self.root and n.tag != tag:
            n = n.parent
        if n is not self.root:
            self.cur = n.parent

    def handle_data(self, d):
        if not self.skip and d.strip():
            self.cur.kids.append(d)


def art_text(n):
    if isinstance(n, str):
        return n
    if n.tag == "br":
        return "\n"
    return "".join(art_text(k) for k in n.kids)


def art_clean(t):
    return re.sub(r"[ \t\r\f\v]+", " ", re.sub(r"\s*\n\s*", "\n", t)).strip()


def art_img_src(n, base):
    a = n.attrs
    src = a.get("data-src") or a.get("data-lazy-src") or a.get("data-original") or a.get("src") or ""
    ss = a.get("srcset") or a.get("data-srcset") or ""
    if ss:   # the largest picture in the srcset
        best = 0
        for part in ss.split(","):
            bits = part.strip().split()
            if bits:
                w = int(re.sub(r"\D", "", bits[1]) or 0) if len(bits) > 1 else 1
                if w >= best:
                    best, src = w, bits[0]
    if not src or src.startswith("data:"):
        return ""
    return urllib.parse.urljoin(base, src)


ART_SPONSOR = re.compile(r"^(presented by|sponsored by|paid (content|post)|partner content|in partnership with)\b|any health claims made are|not those of \w+\.?$|consult a (physician|doctor) before", re.I)
ART_SHORT = ("uncrate.com",)   # sites whose posts are naturally a paragraph or two: shown as the whole story


def art_blocks(root, base, narrow=False):
    # sponsor blocks ("Presented by ...", the disclaimer under it): the container they sit in is left out entirely
    # (narrow: when that would leave nothing, only the sponsor lines and the ad paragraph right before them go)
    bad = set()
    def mark(n):
        if isinstance(n, str):
            return
        if n.tag in ("p", "div", "span", "em", "small") and ART_SPONSOR.search(art_clean(art_text(n))) and len(art_clean(art_text(n))) < 300:
            bad.add(id(n))
            if n.parent is not None:
                if not narrow:
                    bad.add(id(n.parent))
                else:
                    sib = [k for k in n.parent.kids if not isinstance(k, str)]
                    i = sib.index(n)
                    if i > 0 and sib[i - 1].tag == "p" and not ART_SPONSOR.search(art_clean(art_text(sib[i - 1]))):
                        bad.add(id(sib[i - 1]))
            return
        for k in n.kids:
            mark(k)
    mark(root)
    # find the element holding the most paragraph text: that's the story
    score = {}
    def walk(n, depth=0):
        if isinstance(n, str) or id(n) in bad:
            return
        if n.tag == "p":
            t = art_clean(art_text(n))
            if len(t) > 50:
                p, up = n.parent, 0
                while p is not None and up < 3:
                    e = score.setdefault(id(p), [p, 0])
                    e[1] += len(t) / (1 + up * 0.5)
                    p, up = p.parent, up + 1
        for k in n.kids:
            walk(k, depth + 1)
    walk(root)
    if not score:
        return []
    main = max(score.values(), key=lambda x: x[1])[0]
    out, seen_img = [], set()
    def emit(n):
        if isinstance(n, str) or id(n) in bad:
            return
        t = n.tag
        if t == "p":
            imgs = [k for k in n.kids if not isinstance(k, str) and k.tag in ("img", "picture")]
            txt = art_clean(art_text(n))
            if txt and len(txt) > 1:
                out.append({"k": "p", "t": txt})
            for i in imgs:
                emit(i)
            return
        if t in ("h2", "h3", "h4"):
            txt = art_clean(art_text(n))
            if 2 < len(txt) < 160:
                out.append({"k": "h", "t": txt})
            return
        if t == "blockquote":
            txt = art_clean(art_text(n))
            if txt:
                out.append({"k": "q", "t": txt})
            return
        if t in ("ul", "ol"):
            items = [art_clean(art_text(k)) for k in n.kids if not isinstance(k, str) and k.tag == "li"]
            items = [i for i in items if i]
            if items and sum(len(i) for i in items) > 40:
                out.append({"k": "ol" if t == "ol" else "ul", "items": items[:40]})
            return
        if t == "table":
            rows = []
            def rowwalk(x):
                for k in x.kids:
                    if isinstance(k, str):
                        continue
                    if k.tag == "tr":
                        cells = [{"t": art_clean(art_text(c)), "h": c.tag == "th"} for c in k.kids if not isinstance(c, str) and c.tag in ("td", "th")]
                        if cells:
                            rows.append(cells)
                    else:
                        rowwalk(k)
            rowwalk(n)
            if rows and len(rows) <= 60:
                out.append({"k": "table", "rows": rows})
            return
        if t in ("figure", "picture", "img"):
            img = n if t == "img" else None
            if img is None:
                stack = [n]
                while stack and img is None:
                    x = stack.pop(0)
                    for k in x.kids:
                        if not isinstance(k, str):
                            if k.tag == "img":
                                img = k
                                break
                            stack.append(k)
            cap = ""
            if t == "figure":
                for k in n.kids:
                    if not isinstance(k, str) and k.tag == "figcaption":
                        cap = art_clean(art_text(k))
            if img is not None:
                src = art_img_src(img, base)
                w = int(re.sub(r"\D", "", img.attrs.get("width", "") or "0") or 0)
                if src and src not in seen_img and not (0 < w < 200) and not re.search(r"(logo|icon|sprite|avatar|pixel|1x1|spacer)", src, re.I):
                    seen_img.add(src)
                    out.append({"k": "img", "src": src, "cap": cap[:300] or art_clean(img.attrs.get("alt", ""))[:200], "wide": bool(re.search(r"chart|graph|map|infographic|table", (cap + " " + img.attrs.get("alt", "") + " " + src), re.I))})
            return
        for k in n.kids:
            emit(k)
    emit(main)
    # writer bio boxes (ESPN's "Name ... Staff Writer ... joined ESPN in 2017 ... Follow on X") are not the story
    bio = re.compile(r"follow on (x|twitter)|staff writer|senior writer|\bcovers the .{3,40} for \w+|joined \w+ in (19|20)\d\d|is a proud parent|\bcontributor\b", re.I)
    out = [b for b in out if not (b["k"] in ("ul", "ol") and sum(1 for i in b["items"] if bio.search(i)) * 2 >= len(b["items"]))]
    out = [b for b in out if not (b["k"] == "p" and len(re.findall(bio, b["t"])) >= 2)]
    # drop leftovers like "Advertisement", "Read more" and lone credit lines
    out = [b for b in out if not (b["k"] == "p" and re.fullmatch(r"(advertisement|ad|read more.*|watch.*|listen.*|copyright.*|©.*|getty images|ap photo.*|\w+ photo)", b["t"], re.I))]
    return out


def art_lead_from_dek(root, dek):
    """Short-post sites (Uncrate): the page's teaser is the start of the write-up, so the write-up is the
    smallest block whose text begins with it. Shipping notices, sponsor blocks and related items never do."""
    key = re.sub(r"\W+", " ", re.sub(r"(\.\.\.|…)\s*$", "", dek)).strip().lower()[:70]
    if len(key) < 30:
        return []
    found = []
    def walk(n):
        if isinstance(n, str):
            return
        t = art_clean(art_text(n))
        if re.sub(r"\W+", " ", t).strip().lower().startswith(key) and len(t) >= len(key):
            found.append(t)
        for k in n.kids:
            walk(k)
    walk(root)
    if not found:
        return []
    t = min(found, key=len)   # the innermost block: just the write-up
    t = re.sub(r"\s*((buy|shop|get it|see it)\b[^\n]{0,60}?(\$[\d,.]+\+?)?|\$[\d,.]+\+?)\s*$", "", t, flags=re.I)   # the store link under it
    t = re.sub(r"([a-z0-9\)])(?=(buy|shop) (from|at|now)\b)", r"\1 ", t)
    return [{"k": "p", "t": x.strip()} for x in t.split("\n") if len(x.strip()) > 1]


def art_meta(html_text, base):
    def m(prop):
        r = re.search(r'<meta[^>]+(?:property|name)=["\']' + prop + r'["\'][^>]+content=["\']([^"\']*)', html_text, re.I) or \
            re.search(r'<meta[^>]+content=["\']([^"\']*)["\'][^>]+(?:property|name)=["\']' + prop + r'["\']', html_text, re.I)
        return html.unescape(r.group(1)).strip() if r else ""
    by = m("author") or m("article:author")
    if by.startswith("http"):
        by = ""
    return {"title": m("og:title") or m("twitter:title"), "dek": m("og:description") or m("description"),
            "img": urllib.parse.urljoin(base, m("og:image")) if m("og:image") else "", "by": by[:120],
            "site": m("og:site_name"), "at": m("article:published_time")}


def art_fetch(url):
    hit = ART_CACHE.get(url)
    if hit and time.time() - hit["got"] < 6 * 3600:
        return hit
    r = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 14_0) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Safari/605.1.15",
                                             "Accept-Language": "en-US,en;q=0.9"})
    with urllib.request.urlopen(r, timeout=15) as resp:
        final = resp.geturl()
        raw = resp.read(4_000_000)
        cs = resp.headers.get_content_charset() or "utf-8"
    page = raw.decode(cs, "ignore")
    meta = art_meta(page, final)
    p = ArtParser()
    try:
        p.feed(page)
    except Exception:
        pass
    short = any(h in urllib.parse.urlparse(final).netloc for h in ART_SHORT)
    blocks = art_lead_from_dek(p.root, meta.get("dek", "")) if short else []
    if not blocks:
        blocks = art_blocks(p.root, final)
    if not any(b["k"] == "p" for b in blocks):
        blocks = art_blocks(p.root, final, narrow=True)
    words = sum(len(b.get("t", "").split()) for b in blocks)
    # a story's first photo usually repeats the og image; keep it as the lead photo instead
    out = {"url": final, "meta": meta, "blocks": blocks[:220], "words": words, "full": words >= 180 or (short and words > 20), "got": time.time()}
    ART_CACHE[url] = out
    if len(ART_CACHE) > 120:
        for k in sorted(ART_CACHE, key=lambda k: ART_CACHE[k]["got"])[:40]:
            ART_CACHE.pop(k, None)
    return out


class PapHandler(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, body, ctype="application/json", cache=None):
        try:
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Access-Control-Allow-Origin", "*")
            self.send_header("Cache-Control", cache or ("no-store" if ctype == "application/json" else "max-age=86400"))
            self.end_headers()
            self.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass   # the phone stopped waiting

    def do_GET(self):
        p = urllib.parse.urlparse(self.path).path.rstrip("/")
        if p == "/news/refresh":   # the dashboard's refresh button: fetch every feed now
            NEWS_KICK.set()
            return self.send(200, b'{"ok":true}')
        if p in ("/news/vote", "/news/forget"):   # thumbs from the dashboard, and the undo on its "Your picks" page
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            votes = news_votes()
            if p == "/news/vote" and q.get("url"):
                if q.get("v") in ("1", "-1"):
                    votes[q["url"]] = {"v": int(q["v"]), "t": q.get("t", "")[:300], "src": q.get("src", "")[:80], "at": int(time.time())}
                else:
                    votes.pop(q["url"], None)
            elif p == "/news/forget":
                term, src = q.get("term", "").lower(), q.get("src", "")
                votes = {u: v for u, v in votes.items() if not ((term and term in news_words(v.get("t", ""))) or (src and v.get("src") == src))}
            news_votes_save(votes)
            threading.Timer(3, NEWS_KICK.set).start()   # rebuild the digest soon so the list reflects it
            return self.send(200, json.dumps(news_prefs()).encode())
        if p == "/article":   # the news reader: an article's text, photos and tables
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            u = (q.get("url") or [""])[0]
            if not re.match(r"https?://", u):
                return self.send(400, b'{"err":"no url"}')
            try:
                a = art_fetch(u)
                return self.send(200, json.dumps({k: v for k, v in a.items() if k != "got"}).encode())
            except Exception as x:
                return self.send(200, json.dumps({"url": u, "err": str(x)[:200], "blocks": [], "full": False}).encode())
        if p == "/recipe":   # the recipe grabber (page with a link box; ?u=<post link>; &fmt=json for the phone shortcut)
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            if (q.get("fmt") or [""])[0] == "json":
                try:
                    r = rc_grab((q.get("u") or [""])[0])
                    if (q.get("save") or [""])[0] == "1" and r["found"]:
                        r["paprika_uid"], r["already"] = pap_save(r)
                    return self.send(200, json.dumps(r).encode())
                except Exception as x:
                    return self.send(200, json.dumps({"err": str(x)[:200]}).encode())
            return self.send(200, rc_page(q), "text/html; charset=utf-8", "no-store")
        if p == "/planes/view":   # ?n=&s=&w=&e= the dashboard map's window (capped ~250 mi across); ?off=1 back to the house
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            if q.get("off"):
                PLANE_VIEW.update(b=None, t=0, new=True)
                return self.send(200, b'{"ok":true}')
            try:
                n, s_, w, e = (float(q[k]) for k in ("n", "s", "w", "e"))
            except Exception:
                return self.send(400, b'{"err":"bad box"}')
            lat, lon = (n + s_) / 2, (w + e) / 2
            half = min(max((n - s_) * 69 / 2, (e - w) * 69 * math.cos(math.radians(lat)) / 2), 125)   # never more than ~250 mi across
            box = tuple(round(x, 3) for x in fr_box(lat, lon, max(5, half)))
            if box != PLANE_VIEW["b"]:
                PLANE_VIEW["new"] = True
            PLANE_VIEW.update(b=box, t=time.time())
            return self.send(200, json.dumps({"ok": True, "box": box}).encode())
        if p.startswith("/spotify/"):
            q = {k: v[0] for k, v in urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).items()}
            who = q.get("who", "")
            if p == "/spotify/login":   # open this on the hub Mac itself, once per person
                if who not in ("Gus", "Stephanie", "Georgie"):
                    return self.send(400, sp_page("Add ?who=Gus (or Stephanie, or Georgie) to the address."), "text/html; charset=utf-8")
                import hashlib, secrets
                ver = secrets.token_urlsafe(64)
                st = secrets.token_urlsafe(12)
                SP_PENDING[st] = (who, ver)
                ch = base64.urlsafe_b64encode(hashlib.sha256(ver.encode()).digest()).decode().rstrip("=")
                url = "https://accounts.spotify.com/authorize?" + urllib.parse.urlencode({"response_type": "code", "client_id": SP_CID, "scope": "user-follow-read playlist-read-private playlist-modify-private playlist-modify-public",
                      "redirect_uri": SP_RED, "code_challenge_method": "S256", "code_challenge": ch, "state": st, "show_dialog": "true"})
                self.send_response(302)
                self.send_header("Location", url)
                self.end_headers()
                return
            if p == "/spotify/cb":
                got = SP_PENDING.pop(q.get("state", ""), None)
                if not got or not q.get("code"):
                    return self.send(400, sp_page("That didn't work (%s). Try the link again." % htmlmod.escape(q.get("error", "expired"))), "text/html; charset=utf-8")
                try:
                    j = sp_token_req({"grant_type": "authorization_code", "code": q["code"], "redirect_uri": SP_RED, "code_verifier": got[1]})
                    t = sp_tokens()
                    t[got[0]] = j["refresh_token"]
                    json.dump(t, open(SP_FILE, "w"))
                    SP_ACCESS.pop(got[0], None)
                    SP_ART.pop(got[0], None)
                    log("spotify: linked", got[0])
                    return self.send(200, sp_page("<b>%s's Spotify is linked \u2713</b><p>The artists %s follows now show on the dashboard.</p>" % (got[0], got[0])), "text/html; charset=utf-8", "no-store")
                except Exception as x:
                    return self.send(200, sp_page("Couldn't link: %s" % htmlmod.escape(str(x)[:200])), "text/html; charset=utf-8", "no-store")
            if p == "/spotify/artists":
                try:
                    return self.send(200, json.dumps({"who": who, "artists": sp_artists(who)}).encode())
                except Exception as x:
                    return self.send(200, json.dumps({"who": who, "artists": [], "err": str(x)[:200], "linked": who in sp_tokens()}).encode())
            if p == "/spotify/suggest":   # ?q=herm : artist names while typing
                try:
                    a = sp_api(who or "Gus", "/search?" + urllib.parse.urlencode({"q": q.get("q", ""), "type": "artist", "limit": 6})).get("artists", {}).get("items", [])
                    pic = lambda x: (sorted(x.get("images") or [], key=lambda i: abs((i.get("width") or 0) - 64)) or [{}])[0].get("url", "")
                    return self.send(200, json.dumps({"q": q.get("q", ""), "artists": [{"name": x["name"], "img": pic(x)} for x in a]}).encode())
                except Exception as x:
                    return self.send(200, json.dumps({"artists": [], "err": str(x)[:200]}).encode())
            if p == "/spotify/make":   # ?who=Gus&name=Hermanos Gutierrez
                try:
                    return self.send(200, json.dumps(sp_make_artist(who or "Gus", q.get("name", "").strip())).encode())
                except Exception as x:
                    return self.send(200, json.dumps({"err": str(x)[:300]}).encode())
            if p == "/spotify/where":   # ?track=<id>: is this song in someone's artist playlist (so the dashboard shows the thumbs-down)
                try:
                    return self.send(200, json.dumps({"in": [pl["name"] for _, pl in sp_where(q.get("track", ""))]}).encode())
                except Exception as x:
                    return self.send(200, json.dumps({"in": [], "err": str(x)[:200]}).encode())
            if p == "/spotify/drop":
                if not re.fullmatch(r"[A-Za-z0-9]{22}", q.get("track", "")):
                    return self.send(400, b'{"err":"bad track"}')
                try:
                    return self.send(200, json.dumps({"removed": sp_drop(q["track"])}).encode())
                except Exception as x:
                    return self.send(200, json.dumps({"removed": [], "err": str(x)[:300]}).encode())
            if p == "/spotify/play":
                if not re.fullmatch(r"media_player\.[\w]+", q.get("player", "")) or not re.fullmatch(r"\w+", q.get("artist", "")):
                    return self.send(400, b'{"err":"bad request"}')
                def go():
                    try:
                        sp_play(who, q["artist"], q.get("mode", "all"), q["player"])
                    except Exception as x:
                        log("spotify play:", x)
                threading.Thread(target=go, daemon=True).start()
                return self.send(200, b'{"ok":true}')
        if p == "/paprika/home":
            return self.send(200, json.dumps({"recipes": PAP["list"], "meals": PAP["meals"], "groceries": PAP["groceries"], "at": PAP["at"], "err": PAP["err"]}).encode())
        m = re.match(r"/paprika/recipe/([\w-]+)$", p)
        if m and m.group(1) in PAP["recipes"]:
            r = PAP["recipes"][m.group(1)]
            keep = {k: r.get(k) for k in ("uid", "name", "ingredients", "directions", "notes", "servings", "prep_time", "cook_time", "total_time", "source", "source_url", "rating", "has_photo", "nutritional_info", "description")}
            keep["cats"] = [PAP["cats"].get(c, "") for c in (r.get("categories") or []) if PAP["cats"].get(c)]
            return self.send(200, json.dumps(keep).encode())
        m = re.match(r"/paprika/photo/([\w-]+)\.jpg$", p)
        if m:
            f = os.path.join(PAP_DIR, "photos", m.group(1) + ".jpg")
            if os.path.exists(f):
                return self.send(200, open(f, "rb").read(), "image/jpeg")
        self.send(404, b"{}")


# ---------- recipe grabber: paste or share a post's link (Instagram, TikTok, a recipe site) and get the recipe out of it ----------
# http://<hub>:8788/recipe  (over Tailscale: http://macbook-pro:8788/recipe). Free: reads the caption / the page's recipe data, no AI.
import html as htmlmod

RC_UA = {"User-Agent": "Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.0 Mobile/15E148 Safari/604.1",
         "Accept-Language": "en-US,en;q=0.9"}


def rc_get(url, ua=None):
    r = urllib.request.Request(url, headers=ua or RC_UA)
    with urllib.request.urlopen(r, timeout=20) as resp:
        return resp.read().decode("utf-8", "replace"), resp.geturl()


def rc_text(h):
    h = re.sub(r"(?i)<br\s*/?>", "\n", h)
    h = re.sub(r"(?s)<[^>]+>", "", h)
    return htmlmod.unescape(h).strip()


def rc_meta(page, name):
    m = re.search(r'<meta[^>]+(?:property|name)="%s"[^>]+content="([^"]*)"' % re.escape(name), page) or \
        re.search(r'<meta[^>]+content="([^"]*)"[^>]+(?:property|name)="%s"' % re.escape(name), page)
    return htmlmod.unescape(m.group(1)) if m else ""


def rc_ldjson(page):   # recipe sites publish the recipe itself as schema.org data
    for blob in re.findall(r'(?s)<script[^>]+application/ld\+json[^>]*>(.*?)</script>', page):
        try:
            d = json.loads(blob.strip())
        except Exception:
            continue
        todo = d if isinstance(d, list) else [d]
        while todo:
            x = todo.pop(0)
            if isinstance(x, dict):
                if "@graph" in x:
                    todo += x["@graph"]
                t = x.get("@type")
                if t == "Recipe" or (isinstance(t, list) and "Recipe" in t):
                    steps = []
                    for st in x.get("recipeInstructions") or []:
                        if isinstance(st, str):
                            steps.append(rc_text(st))
                        elif isinstance(st, dict):
                            if st.get("itemListElement"):
                                steps += [rc_text(i.get("text", "")) for i in st["itemListElement"] if isinstance(i, dict)]
                            else:
                                steps.append(rc_text(st.get("text", "")))
                    img = x.get("image")
                    if isinstance(img, list):
                        img = img[0] if img else ""
                    if isinstance(img, dict):
                        img = img.get("url", "")
                    return {"name": rc_text(x.get("name", "")), "ingredients": [rc_text(i) for i in x.get("recipeIngredient") or []],
                            "steps": [t for t in steps if t], "servings": str(x.get("recipeYield") or "").strip("[]'\""), "image": img or ""}
    return None


def rc_caption(url):
    """The post's words: Instagram's embed page, else the page's share text. Returns (caption, author, image, recipe-from-page)."""
    m = re.search(r"instagram\.com/(?:[\w.]+/)?(?:p|reel|reels|tv)/([\w-]+)", url)
    if m:
        code = m.group(1)
        try:
            page, _ = rc_get("https://www.instagram.com/p/%s/embed/captioned/" % code)
            c = re.search(r'(?s)<div class="Caption">(.*?)<div class="CaptionComments"', page) or re.search(r'(?s)<div class="Caption">(.*?)</div>', page)
            if c:
                cap = c.group(1)
                who = re.search(r'(?s)<a class="CaptionUsername"[^>]*>(.*?)</a>', cap)
                cap = re.sub(r'(?s)<a class="CaptionUsername".*?</a>', "", cap)
                img = re.search(r'<img class="EmbeddedMediaImage"[^>]+src="([^"]+)"', page)
                return rc_text(cap), rc_text(who.group(1)) if who else "", htmlmod.unescape(img.group(1)) if img else "", None
        except Exception as x:
            log("recipe embed:", x)
    page = ""
    for ua in (RC_UA, {"User-Agent": "facebookexternalhit/1.1"}):
        try:
            page, _ = rc_get(url, ua)
        except Exception as x:
            log("recipe page:", x)
            continue
        ld = rc_ldjson(page)
        if ld and ld["ingredients"]:
            return "", rc_meta(page, "og:site_name"), ld["image"] or rc_meta(page, "og:image"), ld
        d = rc_meta(page, "og:description") or rc_meta(page, "description")
        if d:
            q = re.search(r':\s*["\u201c](.*)["\u201d]\s*\.?$', d, re.S)   # Instagram: '12 likes - user on May 1: "caption"'
            who = re.search(r"-\s*([\w.]+)\s+on\s", d)
            return (q.group(1) if q else d), (who.group(1) if who else rc_meta(page, "og:site_name")), rc_meta(page, "og:image"), None
    raise Exception("couldn't read that post (it may be private, or the site blocked it)")


RC_ING = re.compile(r"(?i)^\s*(?:[-\u2022*\u25aa\u25cf\u2013\u2714\u2705\u27a1\ufe0f]+\s*)?(?:\d|[\u00bc-\u00be\u2150-\u215e]|a\s+(?:pinch|dash|handful)|pinch|dash|salt|pepper|to taste)")
RC_UNIT = re.compile(r"(?i)\b(cups?|tbsps?|tablespoons?|tsps?|teaspoons?|oz|ounces?|lbs?|pounds?|grams?|g|kg|ml|l|cloves?|cans?|sticks?|pinch|slices?|large|medium|small|bunch)\b")
RC_STEP = re.compile(r"(?i)^\s*(?:step\s*\d+|\d+\s*[.)\-:]|\d\ufe0f\u20e3)\s*")


def rc_parse(cap):
    lines = [l.strip() for l in cap.replace("\r", "").split("\n")]
    lines = [l for l in lines if l and not re.fullmatch(r"(#\S+\s*)+", l)]
    name = ""
    for l in lines:
        t = re.sub(r"[^\w\s'&,-]", "", l).strip()
        if len(t) > 3:
            name = t[:80]
            break
    ing, steps, mode = [], [], None
    for l in lines:
        low = re.sub(r"[^a-z ]", "", l.lower()).strip()
        if re.match(r"^(ingredients?|what you need|you need|for the \w+|shopping list)\b", low) and len(low) < 40:
            mode = "i"; continue
        if re.match(r"^(instructions?|directions?|method|steps?|how to( make( it)?)?|preparation|to make)\b", low) and len(low) < 40:
            mode = "s"; continue
        clean = re.sub(r"^\s*[-\u2022*\u25aa\u25cf\u2013\u2714\u2705\u27a1\ufe0f]+\s*", "", l)
        if mode == "i" and not RC_STEP.match(l):
            ing.append(clean)
        elif mode == "s" or RC_STEP.match(l):
            if len(clean) > 3:
                steps.append(RC_STEP.sub("", clean))
        elif RC_ING.match(l) and (RC_UNIT.search(l) or len(l) < 45):
            ing.append(clean)
    return {"name": name, "ingredients": ing, "steps": steps}


# Recipe only on screen in the video (or photo): download it, grab a frame every second or so, and read the text with macOS's own
# text reader (Vision). Runs as a small separate Python script through pyobjc (pip3 install --user pyobjc-framework-Vision
# pyobjc-framework-AVFoundation), so nothing has to be compiled on the hub.
RC_OCR_PY = r"""
import sys
import Vision, Quartz, AVFoundation, CoreMedia
from Foundation import NSURL
path, most = sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 90.0
def ocr(cg):
    req = Vision.VNRecognizeTextRequest.alloc().init()
    req.setRecognitionLevel_(0)
    req.setUsesLanguageCorrection_(True)
    h = Vision.VNImageRequestHandler.alloc().initWithCGImage_options_(cg, None)
    h.performRequests_error_([req], None)
    res = sorted(req.results() or [], key=lambda o: -o.boundingBox().origin.y)
    out = []
    for o in res:
        c = o.topCandidates_(1)
        if c:
            out.append(c[0].string())
    return out
url = NSURL.fileURLWithPath_(path)
if path.lower().rsplit(".", 1)[-1] in ("jpg", "jpeg", "png", "webp", "heic"):
    src = Quartz.CGImageSourceCreateWithURL(url, None)
    cg = Quartz.CGImageSourceCreateImageAtIndex(src, 0, None) if src else None
    if cg:
        print("\n".join(ocr(cg)))
    sys.exit(0)
asset = AVFoundation.AVURLAsset.URLAssetWithURL_options_(url, None)
gen = AVFoundation.AVAssetImageGenerator.assetImageGeneratorWithAsset_(asset)
gen.setAppliesPreferredTrackTransform_(True)
tol = CoreMedia.CMTimeMakeWithSeconds(0.3, 600)
gen.setRequestedTimeToleranceBefore_(tol)
gen.setRequestedTimeToleranceAfter_(tol)
dur = CoreMedia.CMTimeGetSeconds(asset.duration())
step = max(1.0, dur / most)
t = 0.5
while t < dur:
    r = gen.copyCGImageAtTime_actualTime_error_(CoreMedia.CMTimeMakeWithSeconds(t, 600), None, None)
    cg = r[0] if isinstance(r, tuple) else r
    if cg:
        print("---")
        print("\n".join(ocr(cg)))
    sys.stdout.flush()
    t += step
"""
RC_SCREEN = False   # reading the words in the video: off (Jan 1 test got only patchy subtitles); caption recipes only
RC_LOCK = threading.Lock()   # one video at a time (a double tap on Get recipe used to start two)
RC_DIR = os.path.join(HOME, "rc_tmp")


def rc_media(url):
    """Download the post's video (or its photo) to a temp file. Instagram's embed page first, then yt-dlp if it's installed."""
    import subprocess, shutil, sys
    os.makedirs(RC_DIR, exist_ok=True)
    for f in os.listdir(RC_DIR):
        try:
            os.remove(os.path.join(RC_DIR, f))
        except Exception:
            pass
    m = re.search(r"instagram\.com/(?:[\w.]+/)?(?:p|reel|reels|tv)/([\w-]+)", url)
    img = ""
    if m:
        try:
            page, _ = rc_get("https://www.instagram.com/p/%s/embed/captioned/" % m.group(1))
            v = re.search(r'\\?"video_url\\?"\s*:\s*\\?"(.*?)\\?"', page) or re.search(r'<video[^>]+src="([^"]+)"', page)
            if v:
                vu = v.group(1).replace("\\\\/", "/").replace("\\/", "/").replace("\\u0026", "&").replace("&amp;", "&")
                if vu.startswith("http"):
                    f = os.path.join(RC_DIR, "v.mp4")
                    r = urllib.request.Request(vu, headers=RC_UA)
                    with urllib.request.urlopen(r, timeout=60) as resp, open(f, "wb") as out:
                        out.write(resp.read())
                    if os.path.getsize(f) > 10000:
                        return f
            im = re.search(r'<img class="EmbeddedMediaImage"[^>]+src="([^"]+)"', page)
            img = htmlmod.unescape(im.group(1)) if im else ""
        except Exception as x:
            log("recipe video (embed):", x)
    ytdlp = shutil.which("yt-dlp")
    cmd = [ytdlp] if ytdlp else [sys.executable, "-m", "yt_dlp"]
    try:
        r = subprocess.run(cmd + ["-q", "--no-warnings", "-f", "mp4/best", "-o", os.path.join(RC_DIR, "y.%(ext)s"), url],
                           capture_output=True, text=True, timeout=180)
        got = [os.path.join(RC_DIR, f) for f in os.listdir(RC_DIR) if f.startswith("y.")]
        if got:
            return got[0]
        if r.stderr:
            log("recipe video (yt-dlp):", r.stderr.strip()[-200:])
    except Exception as x:
        log("recipe video (yt-dlp):", x)
    if img:   # a photo post: read the picture instead
        f = os.path.join(RC_DIR, "p.jpg")
        with urllib.request.urlopen(urllib.request.Request(img, headers=RC_UA), timeout=30) as resp, open(f, "wb") as out:
            out.write(resp.read())
        return f
    raise Exception("couldn't download the video (Instagram may have blocked it)")


def rc_screen_text(url):
    import subprocess
    import sys
    f = rc_media(url)
    log("recipe: reading the words in", os.path.basename(f), "(%d KB)" % (os.path.getsize(f) // 1024))
    helper = os.path.join(HOME, "rc_ocr.py")
    if not os.path.exists(helper) or open(helper).read() != RC_OCR_PY:
        open(helper, "w").write(RC_OCR_PY)
    r = subprocess.run([sys.executable, helper, f, "90"], capture_output=True, text=True, timeout=600)
    if r.returncode != 0 and not r.stdout.strip():
        err = (r.stderr or "").strip().split("\n")[-1]
        if "No module named" in err:
            raise Exception("the text reader isn't installed yet (pyobjc)")
        raise Exception("text reader: " + err[-200:])
    seen, out = set(), []
    for l in r.stdout.split("\n"):   # the same words sit on screen for many frames: keep each line once, in order
        l = l.strip()
        k = re.sub(r"[^a-z0-9]", "", l.lower())
        if l == "---" or len(k) < 3 or k in seen:
            continue
        seen.add(k)
        out.append(l)
    return "\n".join(out)


def rc_grab(url):
    cap, who, img, ld = rc_caption(url)
    r = ld or rc_parse(cap)
    screen = ""
    if RC_SCREEN and not ld and not (r["ingredients"] and r["steps"]):   # not all in the caption: read the words shown in the video / photo too
        try:
            with RC_LOCK:
                screen = rc_screen_text(url)
            r2 = rc_parse((cap + "\n" if cap else "") + screen)
            if len(r2["ingredients"]) + len(r2["steps"]) > len(r["ingredients"]) + len(r["steps"]):
                r2["name"] = r["name"] or r2["name"]
                r = r2
        except Exception as x:
            log("recipe screen text:", x)
            screen = "(" + str(x)[:200] + ")"
    site = next((n for k, n in (("instagram.", "Instagram"), ("tiktok.", "TikTok"), ("facebook.", "Facebook"), ("fb.watch", "Facebook"),
                                 ("youtube.", "YouTube"), ("youtu.be", "YouTube"), ("pinterest.", "Pinterest")) if k in url.lower()), "")
    if site:   # "(Instagram)" in every title, so a search in Paprika finds everything that came from there
        r["name"] = "%s (%s)" % (r.get("name") or "Recipe", site)
    r.update({"screen": screen, "source": who, "url": url, "site": site, "image": r.get("image") or img, "caption": cap, "found": bool(r["ingredients"] or r["steps"])})
    return r


def pap_save(r):
    """Add one recipe to Paprika (new uid each time) and tell the apps to sync. Returns (uid, already_there)."""
    import hashlib, uuid
    key = lambda x: re.sub(r"[?#].*$", "", x or "").rstrip("/").lower()
    img = b""
    if r.get("image"):   # Paprika won't fetch a picture from a link, so send the picture itself
        try:
            img = urllib.request.urlopen(urllib.request.Request(r["image"], headers=RC_UA), timeout=30).read()
        except Exception as x:
            log("recipe photo:", x)
    uid, created = None, time.strftime("%Y-%m-%d %H:%M:%S")
    for u, have in PAP["recipes"].items():   # already saved from this post? don't make a second copy (add its photo if it had none)
        if r.get("url") and key(have.get("source_url")) == key(r["url"]) and not have.get("in_trash"):
            if have.get("has_photo") or not img:
                return u, True
            uid, created = u, have.get("created") or created
    uid = uid or str(uuid.uuid4()).upper()
    steps = r.get("steps") or []
    rec = {"uid": uid, "name": r.get("name") or "Recipe", "ingredients": "\n".join(r.get("ingredients") or []),
           "directions": "\n\n".join("%d. %s" % (i + 1, t) for i, t in enumerate(steps)) if len(steps) > 1 else "\n".join(steps),
           "description": "", "notes": ("From @%s on %s" % (r["source"], r.get("site") or "the web")) if r.get("source") else "",
           "nutritional_info": "", "servings": r.get("servings") or "", "difficulty": "", "prep_time": "", "cook_time": "", "total_time": "",
           "source": (r.get("site") or r.get("source") or ""), "source_url": re.sub(r"[?#].*$", "", r.get("url") or ""), "image_url": r.get("image") or "",
           "photo": None, "photo_hash": None, "photo_large": None, "photo_url": None, "scale": None, "categories": [], "rating": 0,
           "in_trash": False, "is_pinned": False, "on_favorites": False, "on_grocery_list": False,
           "created": created}
    if img:
        rec["photo"], rec["photo_hash"] = uid + ".jpg", hashlib.sha256(img).hexdigest()
    rec["hash"] = hashlib.sha256(json.dumps(rec, sort_keys=True).encode()).hexdigest()
    bnd = "----gusrecipe" + uuid.uuid4().hex
    body = (("--%s\r\nContent-Disposition: form-data; name=\"data\"; filename=\"data\"\r\nContent-Type: application/octet-stream\r\n\r\n" % bnd).encode()
            + gzip.compress(json.dumps(rec).encode()) + b"\r\n"
            + ((("--%s\r\nContent-Disposition: form-data; name=\"photo_upload\"; filename=\"%s.jpg\"\r\nContent-Type: image/jpeg\r\n\r\n" % (bnd, uid)).encode() + img + b"\r\n") if img else b"")
            + ("--%s--\r\n" % bnd).encode())
    ua = "Paprika Recipe Manager 3/3.8.4 (Macintosh)"
    hdr = None
    try:   # the newer sign-in (a token) if the account has it, else the older email/password one that reading already uses
        if not pap_tok["t"]:
            pap_login()
    except Exception as x:
        log("paprika login:", x)
    if pap_tok["t"]:
        base, hdr = PAP_API + "v2/sync/", {"Authorization": "Bearer " + pap_tok["t"], "User-Agent": ua}
    else:
        auth = base64.b64encode((S["PAPRIKA_EMAIL"] + ":" + S["PAPRIKA_PASSWORD"]).encode()).decode()
        base, hdr = PAP_API + "v1/sync/", {"Authorization": "Basic " + auth, "User-Agent": ua}
    req = urllib.request.Request(base + "recipe/%s/" % uid, data=body, method="POST", headers=dict(hdr, **{"Content-Type": "multipart/form-data; boundary=" + bnd}))
    res = pap_read(req) or {}
    if isinstance(res, dict) and res.get("error"):
        raise Exception(str(res["error"])[:200])
    try:   # ask the phone/iPad apps to pull it now
        pap_read(urllib.request.Request(base + "notify/", data=b"", method="POST", headers=hdr))
    except Exception as x:
        log("paprika notify:", x)
    if img:   # the dashboard shows it right away, without waiting for Paprika
        try:
            os.makedirs(os.path.join(PAP_DIR, "photos"), exist_ok=True)
            open(os.path.join(PAP_DIR, "photos", uid + ".jpg"), "wb").write(img)
        except Exception as x:
            log("recipe photo save:", x)
    PAP["recipes"][uid] = dict(rec, has_photo=bool(img), hash=None)   # hash None: the next sync reads Paprika's own copy
    log("paprika: saved", rec["name"])
    return uid, False


def rc_page(q):
    u = (q.get("u") or [""])[0].strip()
    e = lambda t: htmlmod.escape(t or "")
    body = ""
    if u:
        try:
            r = rc_grab(u)
            if r["found"]:
                if (q.get("save") or [""])[0] == "1":
                    try:
                        _, had = pap_save(r)
                        body += "<p class=ok>%s</p>" % ("Already in Paprika." if had else "Saved to Paprika \u2713")
                    except Exception as x:
                        body += "<p class=err>Couldn't save to Paprika: %s</p>" % e(str(x)[:200])
                else:
                    body += "<a class=save href='/recipe?save=1&u=%s'>Save to Paprika</a>" % e(urllib.parse.quote(u, safe=""))
                body += "<h1>%s</h1><p class=src>%s</p>" % (e(r["name"] or "Recipe"), e(r["source"]))
                if r["image"]:
                    body += "<img src='%s'>" % e(r["image"])
                body += "<h2>Ingredients</h2><ul>%s</ul>" % "".join("<li>%s</li>" % e(i) for i in r["ingredients"]) if r["ingredients"] else ""
                body += "<h2>Steps</h2><ol>%s</ol>" % "".join("<li>%s</li>" % e(i) for i in r["steps"]) if r["steps"] else ""
            else:
                body += "<h1>No recipe found</h1><p>Not in the caption or on screen; it may only be spoken in the video.</p>"
            if r["caption"]:
                body += "<details><summary>Full caption</summary><pre>%s</pre></details>" % e(r["caption"])
            if r.get("screen"):
                body += "<details><summary>Text read from the video</summary><pre>%s</pre></details>" % e(r["screen"])
        except Exception as x:
            body += "<h1>Couldn't read it</h1><p>%s</p>" % e(str(x)[:200])
    form = "<form onsubmit=\"this.querySelector('button').textContent='Reading…'\"><input name=u placeholder='Paste the post link' value='%s'><button>Get recipe</button></form>" % e(u)
    css = ("body{font:17px -apple-system,system-ui,sans-serif;max-width:640px;margin:0 auto;padding:18px;color:#222}form{display:flex;gap:8px}"
           "input{flex:1;font-size:16px;padding:10px;border:1px solid #bbb;border-radius:10px}button{font-size:16px;padding:10px 14px;border:0;border-radius:10px;background:#222;color:#fff}"
           "h1{font-size:24px;margin:22px 0 2px}.src{color:#777;margin:0 0 12px}img{width:100%;border-radius:12px}h2{font-size:18px;margin:20px 0 6px}li{margin:5px 0}"
           "pre{white-space:pre-wrap;font:14px -apple-system,sans-serif;color:#555}summary{margin-top:20px;color:#777}"
           ".save{display:block;text-align:center;margin:18px 0 0;padding:13px;border-radius:12px;background:#d9482b;color:#fff;font-weight:600;text-decoration:none}"
           ".ok{margin:18px 0 0;padding:13px;border-radius:12px;background:#e6f4ea;color:#1e6b34;font-weight:600;text-align:center}.err{margin:18px 0 0;color:#b3261e}")
    return ("<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'><title>Get recipe</title><style>%s</style>%s%s" % (css, form, body)).encode()


# ---------- Spotify artists for the dashboard's Spotify list: the artists each person follows, and "play all their songs" ----------
# Uses the Macan Dash's Spotify app (same client id). Each person links once, on the hub Mac itself, at
# http://127.0.0.1:8788/spotify/login?who=Gus (that exact address must be listed under Redirect URIs in the Spotify developer app).
# Refresh tokens are kept in ~/nowplaying/spotify_tokens.json (never in the repo).
SP_CID = "322720d14efb4c4992d38812daeca636"
SP_RED = "http://127.0.0.1:8788/spotify/cb"
SP_FILE = os.path.join(HOME, "spotify_tokens.json")
SP_PENDING, SP_ACCESS, SP_ART = {}, {}, {}


def sp_tokens():
    try:
        return json.load(open(SP_FILE))
    except Exception:
        return {}


def sp_token_req(params):
    body = urllib.parse.urlencode(dict(params, client_id=SP_CID)).encode()
    r = urllib.request.Request("https://accounts.spotify.com/api/token", data=body, headers={"Content-Type": "application/x-www-form-urlencoded"})
    with urllib.request.urlopen(r, timeout=20) as resp:
        return json.loads(resp.read())


def sp_access(who):
    a = SP_ACCESS.get(who)
    if a and a[1] > time.time() + 60:
        return a[0]
    t = sp_tokens()
    if not t.get(who):
        raise Exception("not linked")
    j = sp_token_req({"grant_type": "refresh_token", "refresh_token": t[who]})
    if j.get("refresh_token") and j["refresh_token"] != t[who]:   # Spotify hands out a new one now and then: keep it
        t[who] = j["refresh_token"]
        json.dump(t, open(SP_FILE, "w"))
    SP_ACCESS[who] = (j["access_token"], time.time() + int(j.get("expires_in", 3600)))
    return j["access_token"]


def sp_api(who, path, data=None, method=None):
    hdr = {"Authorization": "Bearer " + sp_access(who)}
    if data is not None:
        hdr["Content-Type"] = "application/json"
    r = urllib.request.Request("https://api.spotify.com/v1" + path, data=json.dumps(data).encode() if data is not None else None, headers=hdr, method=method)
    try:
        with urllib.request.urlopen(r, timeout=20) as resp:
            t = resp.read()
            return json.loads(t) if t.strip() else {}
    except urllib.error.HTTPError as e:   # say which request and what Spotify said
        raise Exception("Spotify %s %s: %s" % (e.code, path.split("?")[0], e.read()[:200].decode("utf-8", "replace")))


def sp_ha(service, data):
    try:
        return ha("services/media_player/" + service, data)
    except urllib.error.HTTPError as e:
        raise Exception("Home Assistant %s %s: %s" % (e.code, service, e.read()[:200].decode("utf-8", "replace")))


def sp_artists(who):
    c = SP_ART.get(who)
    if c and time.time() - c[0] < 600:
        return c[1]
    out, path = [], "/me/following?type=artist&limit=50"
    for _ in range(10):
        j = sp_api(who, path).get("artists", {})
        for a in j.get("items", []):
            img = sorted(a.get("images") or [], key=lambda i: abs((i.get("width") or 0) - 160))
            out.append({"id": a["id"], "name": a.get("name", ""), "img": img[0]["url"] if img else ""})
        if not j.get("next"):
            break
        path = j["next"].replace("https://api.spotify.com/v1", "")
    out.sort(key=lambda a: re.sub(r"^the\s+", "", a["name"].lower()))
    SP_ART[who] = (time.time(), out)
    return out


def sp_play(who, artist, mode, player):
    """Queue the artist on the Sonos speaker: every album and single shuffled ('all'), or their top 10 ('top')."""
    if mode == "top":
        try:
            tr = sp_api(who, "/artists/%s/top-tracks?market=US" % artist).get("tracks", [])
        except Exception as x:
            log("spotify top tracks:", x)
            name = sp_api(who, "/artists/%s" % artist).get("name", "")
            tr = [t for t in sp_api(who, "/search?" + urllib.parse.urlencode({"q": 'artist:"%s"' % name, "type": "track", "market": "US", "limit": 10})).get("tracks", {}).get("items", [])
                  if any(a.get("id") == artist for a in t.get("artists", []))]
        links = ["https://open.spotify.com/track/" + t["id"] for t in tr[:10]]
    else:
        seen, links, path = set(), [], "/artists/%s/albums?include_groups=album,single&market=US&limit=10" % artist
        for _ in range(20):
            j = sp_api(who, path)
            for al in j.get("items", []):
                k = re.sub(r"\s*[\(\[-].*(remaster|deluxe|edition|version|anniversary|live|expanded|bonus).*$", "", al.get("name", ""), flags=re.I).strip().lower()
                if k in seen:   # the same record again (remaster, deluxe...): keep the first
                    continue
                seen.add(k)
                links.append("https://open.spotify.com/album/" + al["id"])
            if not j.get("next"):
                break
            path = j["next"].replace("https://api.spotify.com/v1", "")
    if not links:
        raise Exception("no songs found")
    for i, u in enumerate(links):
        sp_ha("play_media", {"entity_id": player, "media_content_id": u, "media_content_type": "music",
                                                "enqueue": "replace" if i == 0 else "add"})
    sp_ha("shuffle_set", {"entity_id": player, "shuffle": mode != "top"})
    if mode != "top":
        time.sleep(1.5)
        sp_ha("media_next_track", {"entity_id": player})   # start on a random song, not the first album's first track
    log("spotify: queued", len(links), "albums" if mode != "top" else "tracks", "for", who, "on", player)


# ---------- artist playlists made by the hub ("Hermanos Gutiérrez (Artist)": every song), and thumbs-down removal while playing ----------
SP_ARTPL = {}   # who -> (time, [{"id","name","uris":set}]) : that person's own "(Artist)" playlists and their songs


def sp_paged(who, path, key=None):
    out = []
    for _ in range(60):
        j = sp_api(who, path)
        j = j.get(key, j) if key else j
        out += j.get("items", [])
        if not j.get("next"):
            break
        path = j["next"].replace("https://api.spotify.com/v1", "")
    return out


def sp_both(who, paths, data=None, method=None):   # Spotify renamed some playlist addresses in 2026: try the new one, then the old
    err = None
    for p in paths:
        try:
            return sp_api(who, p, data, method)
        except Exception as x:
            err = x
    raise err


def sp_make_artist(who, name):
    """A private playlist '<Artist> (Artist)' in that person's Spotify with every song from the artist's albums and singles."""
    found = sp_api(who, "/search?" + urllib.parse.urlencode({"q": name, "type": "artist", "limit": 10})).get("artists", {}).get("items", [])
    if not found:
        raise Exception("no artist called " + name)
    plain = lambda t: re.sub(r"[^a-z0-9]", "", htmlmod.unescape(t).lower().replace("é", "e").replace("á", "a").replace("í", "i").replace("ó", "o").replace("ú", "u").replace("ñ", "n"))
    art = next((a for a in found if plain(a["name"]) == plain(name)), found[0])
    albums = sp_paged(who, "/artists/%s/albums?include_groups=album,single&market=US&limit=10" % art["id"])
    albums.sort(key=lambda a: a.get("release_date", ""))   # oldest first, so a later remaster or live copy is the one skipped
    seen, uris = set(), []
    for al in albums:
        for t in sp_paged(who, "/albums/%s/tracks?market=US&limit=50" % al["id"]):
            if not any(x.get("id") == art["id"] for x in t.get("artists", [])):
                continue
            k = re.sub(r"\s*[\(\[-].*(remaster|live|version|edit|mix|demo|acoustic|session).*$", "", t.get("name", ""), flags=re.I).strip().lower()
            if k in seen:
                continue
            seen.add(k)
            uris.append(t["uri"])
    if not uris:
        raise Exception("no songs found for " + art["name"])
    title = "%s (Artist)" % art["name"]
    me = sp_api(who, "/me")
    pl = sp_both(who, ["/me/playlists", "/users/%s/playlists" % me["id"]], {"name": title, "public": False, "description": "Every song by %s. Made by the home hub." % art["name"]}, "POST")
    for i in range(0, len(uris), 100):
        sp_both(who, ["/playlists/%s/items" % pl["id"], "/playlists/%s/tracks" % pl["id"]], {"uris": uris[i:i + 100]}, "POST")
    SP_ARTPL.pop(who, None)
    log("spotify: made", title, "with", len(uris), "songs")
    return {"name": title, "count": len(uris), "url": pl.get("external_urls", {}).get("spotify", "")}


def sp_artist_pls(who):
    c = SP_ARTPL.get(who)
    if c and time.time() - c[0] < 900:
        return c[1]
    me = sp_api(who, "/me")["id"]
    out = []
    for pl in sp_paged(who, "/me/playlists?limit=50"):
        if not pl or (pl.get("owner") or {}).get("id") != me:
            continue
        if not re.search(r"\(\s*artist\s*\)|\bartist collection\s*$", pl.get("name", ""), re.I):
            continue
        try:
            items = sp_paged(who, "/playlists/%s/items?limit=50" % pl["id"])
        except Exception:
            items = sp_paged(who, "/playlists/%s/tracks?limit=100&fields=items(track(uri)),next" % pl["id"])
        out.append({"id": pl["id"], "name": pl["name"], "uris": {(i.get("track") or i.get("item") or {}).get("uri") for i in items}})
    SP_ARTPL[who] = (time.time(), out)
    return out


def sp_where(track):
    """Which linked person's artist playlists hold this song: [(who, playlist)]."""
    uri = "spotify:track:" + track
    hits = []
    for who in sp_tokens():
        try:
            hits += [(who, pl) for pl in sp_artist_pls(who) if uri in pl["uris"]]
        except Exception as x:
            log("spotify where:", who, x)
    return hits


def sp_drop(track):
    uri, out = "spotify:track:" + track, []
    for who, pl in sp_where(track):
        sp_both(who, ["/playlists/%s/items" % pl["id"], "/playlists/%s/tracks" % pl["id"]], {"tracks": [{"uri": uri}], "items": [{"uri": uri}]}, "DELETE")
        pl["uris"].discard(uri)
        out.append(pl["name"])
        log("spotify: removed", track, "from", pl["name"])
    return out


def sp_page(msg):
    return ("<!doctype html><meta name=viewport content='width=device-width,initial-scale=1'><title>Spotify</title>"
            "<body style='font:18px -apple-system,sans-serif;max-width:560px;margin:40px auto;padding:0 18px'>%s</body>" % msg).encode()


def paprika_worker():
    if not S.get("PAPRIKA_EMAIL") or not S.get("PAPRIKA_PASSWORD"):
        log("paprika: no PAPRIKA_EMAIL / PAPRIKA_PASSWORD in secrets.env, skipping")
        return
    try:
        srv = ThreadingHTTPServer(("0.0.0.0", PAP_PORT), PapHandler)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
    except Exception as e:
        log("paprika server:", e)
        return
    while True:
        try:
            pap_sync()
        except Exception as e:
            PAP["err"] = str(e)[:200]
            log("paprika:", e)
        try:
            ha("states/sensor.paprika", {"state": "ok" if not PAP["err"] else "error", "attributes": {
                "friendly_name": "Paprika", "url": "http://%s:%d/paprika/" % (pap_lan_ip(), PAP_PORT), "recipes": len(PAP["list"]),
                "groceries": len(PAP["groceries"]), "updated": int(PAP["at"]), "error": PAP["err"]}})
        except Exception as e:
            log("paprika sensor:", e)
        time.sleep(600)


threading.Thread(target=paprika_worker, daemon=True).start()


ALL_PAUSED = {}


def all_speakers():
    out = {}
    for e in ha("states") or []:
        eid = e.get("entity_id", "")
        if not eid.startswith("media_player."):
            continue
        if e.get("state") == "paused":   # paused keeps its song for 2 min, so play brings it right back
            if time.time() - ALL_PAUSED.setdefault(eid, time.time()) > 120:
                continue
        else:
            ALL_PAUSED.pop(eid, None)
            if e.get("state") != "playing":
                continue
        a = e.get("attributes", {})
        g = a.get("group_members") or [eid]
        if g[0] != eid:   # only the speaker leading a group (or playing alone)
            continue
        m = re.match(CH_RE, a.get("media_channel") or a.get("media_title") or "")
        if not m:
            continue
        num = m.group(1)
        if num in out:
            out[num]["speakers"].append(eid)
            continue
        st = station_for(num)
        info = heard_now(xm_get(st["deeplink"])) if st else None
        if not info:
            continue
        artist, song = info["artist"], info["song"]
        k = nz(artist) + "|" + nz(song) + "|"
        cv = years.get("c:" + k) or {}
        if artist and (k not in years or "c:" + k not in years):
            want_year(artist, song)
        out[num] = {"channel": re.sub(r"^The\s+", "", st.get("name") or m.group(2)), "artist": artist, "title": song,
                    "entity_picture": info["art"], "year": years.get(k, 0),
                    "front_hi": cv.get("front", ""), "back_hi": cv.get("back", ""), "speakers": [eid]}
    return out


def all_tick():
    global all_last, all_sent, all_sent_at
    if time.time() - all_last < ALL_EVERY:
        return
    all_last = time.time()
    try:
        out = all_speakers()
    except Exception as x:
        log("all speakers error:", x)
        return
    if out != all_sent or time.time() - all_sent_at > 300:
        try:
            ha("states/sensor.sxm_now_playing", {"state": str(len(out)) if out else "off",
                                                 "attributes": {"channels": out, "friendly_name": "SiriusXM now playing"}})
            if out != all_sent:
                log("all speakers:", "; ".join(c["channel"] + ": " + c["artist"] + " | " + c["title"] for c in out.values()) or "no SiriusXM")
            all_sent, all_sent_at = out, time.time()
        except Exception as x:
            log("HA sxm sensor error:", x)


shown = None        # what's on the Tidbyt now
not_playing = 0
last_xm, xm_list, xm_for = 0, [], None

log("started")
tuneshine_clear()
ts_on, ts_song, ts_ck, ha_last = False, None, None, None
paused_at = {}
while True:
    try:
        e = ha("states/" + SPEAKER)
        a = e.get("attributes", {})
        if e.get("state") == "playing":
            not_playing = 0
            paused_at.clear()
            title = a.get("media_channel") or a.get("media_title") or ""
            m = re.match(CH_RE, title)
            if m:  # SiriusXM
                st = station_for(m.group(1))
                channel = re.sub(r"^The\s+", "", (st or {}).get("name") or m.group(2))
                if st:
                    xm_list = xm_get(st["deeplink"])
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
                    year_later(artist, song, "" if m else (a.get("media_album_name") or ""), lookup=not m)
                alb0 = a.get("media_album_name") or ""
                y0 = years.get(nz(artist) + "|" + nz(song) + "|" + nz("" if m else alb0), 0)   # year from an earlier play, if any
                url, src = (pic, "sonos") if m else (itunes_cover(artist, song, alb0, y0), "lookup")
                if src == "lookup" and url:
                    LAST_COVER.update({"k": (artist, song), "url": url})
                if not url and pic:
                    url, src = pic, "sonos"
                if url:
                    cover_to(url, artist, song, src)
            # Between Spotify songs Sonos drops its cover for 15-20 s; keep our looked-up cover up meanwhile
            # (clearing here wiped it and made the Tuneshine wait for Sonos's cover)
            have_lookup = (not m) and LAST_COVER.get("k") == (artist, song) and bool(LAST_COVER.get("url"))
            if not pic and ts_on and not have_lookup:
                tuneshine_clear()
                ts_on, ts_song, ts_ck = False, None, None
        elif e.get("state") == "paused" and shown and time.time() - paused_at.setdefault("t", time.time()) < 120:
            pass   # paused: keep the song up (up to 2 min) so pressing play shows it again right away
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
    all_tick()
    time.sleep(POLL)
