#!/usr/bin/env python3
"""Den Tidbyt screens: outside weather + Heat / Dolphins / Canes.
Runs inside Home Assistant (command_line sensor), draws 64x32 pictures and pushes them to the Tidbyt.
The device ID and API key live ONLY in tidbyt_key.txt next to this file on the hub. Never put them in GitHub.
  python3 tidbyt.py          normal run
  python3 tidbyt.py force    redraw and push everything now
"""
import base64, hashlib, io, json, os, sys, time, urllib.error, urllib.request
from datetime import datetime, timedelta, timezone
from PIL import Image, ImageDraw
try:
    from zoneinfo import ZoneInfo
    TZ = ZoneInfo('America/Los_Angeles')
except Exception:
    TZ = None  # falls back to the hub's own clock

HERE = os.path.dirname(os.path.abspath(__file__))
KEYFILE, STATE = os.path.join(HERE, 'tidbyt_key.txt'), os.path.join(HERE, '.tidbyt_state.json')
LAT, LON = 38.35, -120.77  # Jackson, CA
ESPN = 'https://site.api.espn.com/apis/site/v2/sports/'
TEAMS = [
    dict(k='heat', name='HEAT', path='basketball/nba', id='mia', color=(255, 70, 60)),
    dict(k='fins', name='DOLPHINS', path='football/nfl', id='mia', color=(0, 200, 205)),
    dict(k='canes', name='CANES', path='football/college-football', id='2390', color=(255, 130, 30)),
]
WHITE, GRAY, GREEN, RED, AMBER = (235, 235, 235), (130, 130, 130), (70, 220, 90), (255, 80, 70), (255, 190, 60)
WARM, COOL, LINE = (255, 150, 70), (90, 170, 255), (45, 45, 45)

# ---------- pixel fonts ----------
SMALL = {k: v.split() for k, v in {
    'A': '010 101 111 101 101', 'B': '110 101 110 101 110', 'C': '011 100 100 100 011', 'D': '110 101 101 101 110',
    'E': '111 100 110 100 111', 'F': '111 100 110 100 100', 'G': '011 100 101 101 011', 'H': '101 101 111 101 101',
    'I': '111 010 010 010 111', 'J': '001 001 001 101 010', 'K': '101 101 110 101 101', 'L': '100 100 100 100 111',
    'M': '10001 11011 10101 10001 10001', 'N': '1001 1101 1011 1001 1001', 'O': '111 101 101 101 111', 'P': '110 101 110 100 100',
    'Q': '010 101 101 110 011', 'R': '110 101 110 101 101', 'S': '011 100 010 001 110', 'T': '111 010 010 010 010',
    'U': '101 101 101 101 111', 'V': '101 101 101 101 010', 'W': '10001 10001 10101 11011 10001', 'X': '101 101 010 101 101',
    'Y': '101 101 010 010 010', 'Z': '111 001 010 100 111',
    '0': '111 101 101 101 111', '1': '010 110 010 010 111', '2': '111 001 111 100 111', '3': '111 001 011 001 111',
    '4': '101 101 111 001 001', '5': '111 100 111 001 111', '6': '111 100 111 101 111', '7': '111 001 001 010 010',
    '8': '111 101 111 101 111', '9': '111 101 111 001 111',
    '-': '00 00 11 00 00', '/': '001 001 010 100 100', ':': '0 1 0 1 0', '.': '0 0 0 0 1', '@': '0110 1011 1011 1000 0111',
    '&': '010 101 010 101 011', ' ': '00 00 00 00 00'}.items()}
BIG = {k: v.split() for k, v in {  # 6x11, two-pixel strokes, for the temperature
    '0': '011110 111111 110011 110011 110011 110011 110011 110011 110011 111111 011110',
    '1': '001100 011100 111100 001100 001100 001100 001100 001100 001100 111111 111111',
    '2': '011110 111111 110011 000011 000011 000110 001100 011000 110000 111111 111111',
    '3': '011110 111111 110011 000011 000011 001110 000011 000011 110011 111111 011110',
    '4': '000110 001110 011110 010110 110110 110110 111111 111111 000110 000110 000110',
    '5': '111111 111111 110000 110000 111110 111111 000011 000011 110011 111111 011110',
    '6': '011110 111111 110011 110000 111110 111111 110011 110011 110011 111111 011110',
    '7': '111111 111111 000011 000011 000110 000110 001100 001100 011000 011000 011000',
    '8': '011110 111111 110011 110011 110011 011110 110011 110011 110011 111111 011110',
    '9': '011110 111111 110011 110011 110011 111111 011111 000011 110011 111111 011110',
    '-': '0000 0000 0000 0000 0000 1111 1111 0000 0000 0000 0000'}.items()}


def width(s, font=SMALL):
    return sum(len(font.get(c, font.get(' ', font['-']))[0]) + 1 for c in s) - 1 if s else 0


def text(im, x, y, s, col, font=SMALL, right=None, center=None):
    s = str(s).upper()
    if right is not None:
        x = right - width(s, font) + 1
    if center is not None:
        x = center - width(s, font) // 2
    for c in s:
        g = font.get(c) or font.get(' ') or font['-']
        for j, row in enumerate(g):
            for i, b in enumerate(row):
                if b == '1' and 0 <= x + i < 64 and 0 <= y + j < 32:
                    im.putpixel((x + i, y + j), col)
        x += len(g[0]) + 1
    return x


def canvas():
    im = Image.new('RGB', (64, 32))
    return im, ImageDraw.Draw(im)


# ---------- web ----------
def jget(url):
    try:
        rq = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (home dashboard)'})
        with urllib.request.urlopen(rq, timeout=8) as r:
            return json.load(r)
    except Exception:
        return None


def local(dt):
    return dt.astimezone(TZ)


def now():
    return local(datetime.now(timezone.utc))


# ---------- weather ----------
def wmo(c, day, cc):  # same rules as the dashboard's icons
    if cc is not None and c <= 3:
        if cc >= 75: return 'cloud'
        if cc >= 35: return 'partly' if day else 'cloud'
        if cc < 20: return 'sun' if day else 'night'
    if c <= 1: return 'sun' if day else 'night'
    if c == 2: return 'partly' if day else 'cloud'
    if c == 3: return 'cloud'
    if c in (45, 48): return 'fog'
    if 71 <= c <= 77 or c in (85, 86): return 'snow'
    return 'storm' if c >= 95 else 'rain'


def icon(d, kind, x, y):  # 16 x 14
    sun, moon, cl = (255, 200, 40), (225, 225, 190), (175, 185, 195)

    def cloud(cy, col=cl):
        d.ellipse((x + 4, cy, x + 10, cy + 6), fill=col)
        d.ellipse((x + 1, cy + 3, x + 5, cy + 7), fill=col)
        d.ellipse((x + 9, cy + 2, x + 14, cy + 7), fill=col)
        d.rectangle((x + 3, cy + 4, x + 12, cy + 7), fill=col)
    if kind == 'sun':
        d.ellipse((x + 4, y + 3, x + 11, y + 10), fill=sun)
        for px, py in ((7, 0), (8, 0), (7, 13), (8, 13), (1, 6), (1, 7), (14, 6), (14, 7), (3, 2), (12, 2), (3, 11), (12, 11)):
            d.point((x + px, y + py), fill=sun)
    elif kind == 'night':
        d.ellipse((x + 3, y + 1, x + 13, y + 11), fill=moon)
        d.ellipse((x + 7, y - 1, x + 16, y + 8), fill=(0, 0, 0))
    elif kind == 'partly':
        d.ellipse((x + 7, y, x + 14, y + 7), fill=sun)
        cloud(y + 4)
    elif kind == 'cloud':
        cloud(y + 3)
    elif kind == 'fog':
        for i, (a, b) in enumerate(((3, 12), (1, 14), (3, 13), (1, 11))):
            d.line((x + a, y + 2 + i * 3, x + b, y + 2 + i * 3), fill=cl)
    else:
        cloud(y, (130, 140, 155) if kind == 'storm' else cl)
        if kind == 'rain':
            for px in (3, 7, 11):
                d.line((x + px, y + 10, x + px - 1, y + 12), fill=COOL)
        elif kind == 'snow':
            for px, py in ((3, 10), (7, 10), (11, 10), (5, 12), (9, 12)):
                d.point((x + px, y + py), fill=(240, 245, 255))
        else:
            d.line((x + 8, y + 8, x + 6, y + 10), fill=sun)
            d.line((x + 6, y + 10, x + 9, y + 10), fill=sun)
            d.line((x + 9, y + 10, x + 7, y + 13), fill=sun)


def get_weather():
    return jget(f'https://api.open-meteo.com/v1/forecast?latitude={LAT}&longitude={LON}'
                '&current=temperature_2m,weather_code,is_day,cloud_cover'
                '&daily=temperature_2m_max,temperature_2m_min&forecast_days=5'
                '&temperature_unit=fahrenheit&timezone=America%2FLos_Angeles')


def draw_weather(w):
    im, d = canvas()
    c, dy, r = w['current'], w['daily'], lambda v: str(round(v))
    icon(d, wmo(c['weather_code'], c['is_day'], c.get('cloud_cover')), 1, 2)
    x = text(im, 20, 3, r(c['temperature_2m']), WHITE, BIG)
    d.rectangle((x, 3, x + 2, 5), outline=WHITE)
    today = now().strftime('%Y-%m-%d')
    i = dy['time'].index(today) if today in dy['time'] else 0
    hi, lo = dy['temperature_2m_max'], dy['temperature_2m_min']
    text(im, 0, 3, r(hi[i]), WARM, right=62)
    text(im, 0, 10, r(lo[i]), COOL, right=62)
    d.line((0, 18, 63, 18), fill=LINE)
    for n, k in enumerate(range(i + 1, min(i + 4, len(dy['time'])))):
        mid = 10 + n * 22
        text(im, 0, 20, datetime.strptime(dy['time'][k], '%Y-%m-%d').strftime('%a'), GRAY, center=mid)
        a, b = r(hi[k]), r(lo[k])
        if len(a) > 2:  # 100 and up: no room for both
            text(im, 0, 26, a, WARM, center=mid)
        else:
            px = mid - width(a + ' ' + b) // 2
            px = text(im, px, 26, a, WARM)
            text(im, px + 2, 26, b, COOL)
    return im


# ---------- sports ----------
def score(c):
    s = c.get('score')
    if isinstance(s, dict):
        s = s.get('displayValue', s.get('value'))
    return None if s is None else str(s)


def game(ev, t):
    comp = (ev.get('competitions') or [None])[0]
    if not comp or len(comp.get('competitors') or []) < 2:
        return None
    cs = comp['competitors']
    us = next((c for c in cs if str(c.get('team', {}).get('id')) == t['id'] or c.get('team', {}).get('abbreviation') == 'MIA'), None)
    if not us:
        return None
    them = next(c for c in cs if c is not us)
    st = comp.get('status') or ev.get('status') or {}
    ty, tm = st.get('type') or {}, them.get('team') or {}
    logos = tm.get('logos') or [{}]
    try:
        when = datetime.strptime(ev['date'][:16], '%Y-%m-%dT%H:%M').replace(tzinfo=timezone.utc).timestamp()
    except Exception:
        return None
    return dict(id=str(ev.get('id')), at=when, timed=comp.get('timeValid', ev.get('timeValid', True)) is not False,
                done=bool(ty.get('completed')), live=ty.get('state') == 'in', off=ty.get('name') in ('STATUS_POSTPONED', 'STATUS_CANCELED'),
                detail=ty.get('shortDetail') or '', home=us.get('homeAway') == 'home', opp=(tm.get('abbreviation') or tm.get('shortDisplayName') or 'TBD')[:4],
                opplogo=tm.get('logo') or logos[0].get('href') or '', us=score(us), them=score(them), win=us.get('winner') is True, loss=them.get('winner') is True)


def get_team(t):
    base = ESPN + t['path'] + '/teams/' + t['id']
    lists = [jget(base + '/schedule')] + ([jget(base + '/schedule?seasontype=3')] if t['path'].startswith('football') else [])
    info = (jget(base) or {}).get('team') or {}
    if not any(lists) and not info:
        return None
    games = {}
    for ev in [e for l in lists if l for e in l.get('events') or []] + list(info.get('nextEvent') or []):
        g = game(ev, t)
        if g and g['id'] not in games:
            games[g['id']] = g
    # around game time the scoreboard is the freshest source
    if any(not g['done'] and -600 < time.time() - g['at'] < 6 * 3600 for g in games.values()):
        for ev in (jget(ESPN + t['path'] + '/scoreboard') or {}).get('events') or []:
            if str(ev.get('id')) in games:
                g = game(ev, t)
                if g:
                    g['opplogo'] = g['opplogo'] or games[g['id']]['opplogo']
                    games[g['id']] = g
    G = [g for g in games.values() if not g['off']]
    items = (info.get('record') or {}).get('items') or []
    rec = next((x for x in items if x.get('type') == 'total'), items[0] if items else {}).get('summary') or ''
    logo = info.get('logo') or ((info.get('logos') or [{}])[0].get('href') or '')
    done, todo = [g for g in G if g['done']], [g for g in G if not g['done'] and not g['live'] and g['at'] > time.time() - 6 * 3600]
    return dict(rec=rec, logo=logo, live=next((g for g in G if g['live']), None),
                last=max(done, key=lambda g: g['at'], default=None), next=min(todo, key=lambda g: g['at'], default=None))


def logo(url, size, st):
    """ESPN's logo shrunk to a few pixels; remembered so it is only downloaded once."""
    if not url:
        return None
    mem, key = st.setdefault('logos', {}), f'{size}:{url}'
    if key not in mem:
        try:
            rq = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (home dashboard)'})
            with urllib.request.urlopen(rq, timeout=8) as r:
                im = Image.open(io.BytesIO(r.read())).convert('RGBA')
            im = im.crop(im.getchannel('A').getbbox() or (0, 0) + im.size)
            im.thumbnail((size, size), Image.LANCZOS)
            b = io.BytesIO()
            im.save(b, 'PNG')
            if len(mem) > 80:
                mem.clear()
            mem[key] = base64.b64encode(b.getvalue()).decode()
        except Exception:
            return None
    return Image.open(io.BytesIO(base64.b64decode(mem[key]))).convert('RGBA')


def put_logo(im, d, url, x, y, size, st, color, letter):
    lg = logo(url, size, st)
    if lg:
        im.paste(lg, (x + (size - lg.width) // 2, y + (size - lg.height) // 2), lg)
    else:
        d.rectangle((x, y, x + size - 1, y + size - 1), fill=tuple(v // 3 for v in color))
        text(im, 0, y + (size - 5) // 2, letter, WHITE, center=x + size // 2)


def when(g):
    dt, n = local(datetime.fromtimestamp(g['at'], timezone.utc)), now()
    days = (dt.date() - n.date()).days
    day = 'TODAY' if days <= 0 else 'TMRW' if days == 1 else dt.strftime('%a') if days < 7 else f'{dt.month}/{dt.day}'
    if not g['timed']:
        return day
    return f"{day} {dt.hour % 12 or 12}{':%02d' % dt.minute if dt.minute else ''}{'A' if dt.hour < 12 else 'P'}"


def draw_team(t, s, st):
    im, d = canvas()
    g = s['live']
    if g:
        rows = [(t['name'][:5] if t['k'] != 'fins' else 'FINS', s['logo'], g['us'], t['color']), (g['opp'], g['opplogo'], g['them'], WHITE)]
        if g['home']:
            rows.reverse()  # away team on top, like a scoreboard
        for n, (nm, lg, sc, col) in enumerate(rows):
            y = n * 12
            put_logo(im, d, lg, 0, y, 11, st, col, nm[:1])
            text(im, 14, y + 3, nm, col)
            text(im, 0, y, sc if sc and sc.isdigit() else '0', WHITE, BIG, right=62)
        d.line((0, 24, 63, 24), fill=LINE)
        det = g['detail'].upper().replace(' - ', ' ')
        d.rectangle((1, 27, 3, 29), fill=RED)
        text(im, 6, 26, det if width(det) <= 57 else 'LIVE', AMBER)
        return im
    put_logo(im, d, s['logo'], 0, 0, 15, st, t['color'], t['name'][0])
    text(im, 18, 1, t['name'], t['color'])
    text(im, 18, 8, s['rec'], GRAY)
    d.line((0, 16, 63, 16), fill=LINE)
    g = s['last']
    if g:
        x = text(im, 1, 19, 'W' if g['win'] else 'L' if g['loss'] else 'T', GREEN if g['win'] else RED if g['loss'] else AMBER)
        x = text(im, x + 2, 19, f"{g['us']}-{g['them']}", WHITE)
        text(im, 0, 19, ('' if g['home'] else '@') + g['opp'], GRAY, right=62)
    else:
        text(im, 1, 19, 'NO GAMES YET', GRAY)
    g = s['next']
    if g:
        text(im, 1, 26, when(g), AMBER)
        text(im, 0, 26, ('' if g['home'] else '@') + g['opp'], WHITE, right=62)
    else:
        text(im, 1, 26, 'NO GAME SET', GRAY)
    return im


# ---------- push ----------
def creds():
    with open(KEYFILE) as f:
        words = f.read().split()
    key = next((w for w in words if w.startswith('eyJ')), None)
    dev = next((w for w in words if not w.startswith('eyJ') and w.count('-') >= 2), None)
    if not key or not dev:
        raise ValueError
    return dev, key


def webp(im):
    b = io.BytesIO()
    im.save(b, 'WEBP', lossless=True, quality=100)
    return b.getvalue()


def push(dev, key, name, data):
    body = json.dumps(dict(image=base64.b64encode(data).decode(), installationID=name, background=True)).encode()
    rq = urllib.request.Request(f'https://api.tidbyt.com/v0/devices/{dev}/push', data=body, method='POST',
                                headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json'})
    with urllib.request.urlopen(rq, timeout=10):
        pass


def main():
    try:
        dev, key = creds()
    except FileNotFoundError:
        return 'Key file missing'
    except ValueError:
        return 'Key file needs the device ID and the key'
    try:
        with open(STATE) as f:
            st = json.load(f)
    except Exception:
        st = {}
    force, t0, shown, bad = 'force' in sys.argv, time.time(), [], []

    def show(name, im):
        data = webp(im)
        h, old = hashlib.md5(data).hexdigest(), st.setdefault('sent', {}).get(name) or ['', 0]
        if not force and h == old[0] and t0 - old[1] < 3600:
            return shown.append(name)
        push(dev, key, 'den' + name, data)
        st['sent'][name] = [h, t0]
        shown.append(name)

    def run(name, label, fetch, draw, every):
        try:
            mem = st.setdefault('data', {}).get(name)
            if force or not mem or t0 - mem[0] >= every(mem[1]):
                fresh = fetch()
                if fresh:
                    mem = st['data'][name] = [t0, fresh]
            # old news is worse than no update: stop redrawing after 6 hours without fresh data
            if not mem or t0 - mem[0] > 6 * 3600:
                return bad.append(label + ' no data')
            show(name, draw(mem[1]))
        except urllib.error.HTTPError as e:
            bad.append(f'{label} Tidbyt said {e.code}')
        except Exception as e:
            bad.append(f'{label} {type(e).__name__}')

    def pace(s):  # every run around a game, otherwise every 15 minutes
        g = s.get('next')
        return 0 if s.get('live') or (g and g['at'] - t0 < 900) else 900

    run('weather', 'weather', get_weather, draw_weather, lambda _: 600)
    for t in TEAMS:
        run(t['k'], t['k'], lambda: get_team(t), lambda s: draw_team(t, s, st), pace)
    tmp = STATE + '.tmp'
    with open(tmp, 'w') as f:
        json.dump(st, f)
    os.replace(tmp, STATE)
    return (('Problem: ' + ', '.join(bad)) if bad else f"OK {now().strftime('%-I:%M %p')}: " + ', '.join(shown))[:250]


if __name__ == '__main__':
    print(main())
