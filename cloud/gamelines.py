"""Free game-line prices for the Sharp prices tab: NFL, NCAAF, NCAAB and soccer (Jan 1, Dan asked).
Book price: DraftKings spread / total / moneyline from ESPN's public scoreboard (free, no key).
Fair price: Kalshi's spread, total and winner markets (free public API), mid of bid/ask, quotes <= 4c wide,
interpolated to DK's line on the probit scale between Kalshi's own rungs (exchanges.at), never extrapolated.
Rows come out in snapshot format with ex_fair set, so sharp.screen scores them like the NBA props; grade.py grades them
from ESPN final scores (actual()). Costs no Odds API credits. PAPER / testing until graded."""
import re, difflib, datetime as dt, requests
from concurrent.futures import ThreadPoolExecutor
import exchanges as X

KAL = 'https://api.elections.kalshi.com/trade-api/v2'
ESPN = 'https://site.api.espn.com/apis/site/v2/sports'
# sport code -> (ESPN paths, Kalshi series by stat)
SPORTS = dict(
    nfl=(['football/nfl'], dict(home_margin='KXNFLSPREAD', game_total='KXNFLTOTAL', team_win='KXNFLGAME')),
    ncaaf=(['football/college-football'], dict(home_margin='KXNCAAFSPREAD', game_total='KXNCAAFTOTAL', team_win='KXNCAAFGAME')),
    cbb=(['basketball/mens-college-basketball'], dict(home_margin='KXNCAAMBSPREAD', game_total='KXNCAAMBTOTAL', team_win='KXNCAAMBGAME')),
    soc=(['soccer/eng.1', 'soccer/esp.1', 'soccer/ita.1', 'soccer/ger.1', 'soccer/fra.1', 'soccer/uefa.champions'],
         dict(game_total=['KXEPLTOTAL', 'KXLALIGATOTAL', 'KXSERIEATOTAL', 'KXBUNDESLIGATOTAL', 'KXLIGUE1TOTAL', 'KXUCLTOTAL'],
              team_win=['KXEPLGAME', 'KXLALIGAGAME', 'KXSERIEAGAME', 'KXBUNDESLIGAGAME', 'KXLIGUE1GAME', 'KXUCLGAME'])),
)
MON = dict(JAN=1, FEB=2, MAR=3, APR=4, MAY=5, JUN=6, JUL=7, AUG=8, SEP=9, OCT=10, NOV=11, DEC=12)


def _get(url, params=None):
    for _ in range(3):
        try:
            r = requests.get(url, params=params, timeout=20)
            if r.ok: return r.json()
        except Exception: pass
    return {}


def norm_name(s):
    s = s.lower().replace('&', 'and').replace('st.', 'state').replace("'", '')
    return re.sub(r'[^a-z0-9 ]', ' ', s).split()


def sim(a, b):
    a, b = ' '.join(norm_name(a)), ' '.join(norm_name(b))
    if not a or not b: return 0
    if a == b or b.startswith(a + ' ') or a.startswith(b + ' '): return 1.0
    return difflib.SequenceMatcher(None, a, b).ratio()


def espn_games(sport, days):
    """ESPN events on these YYYYMMDD days: dict with names, start, DK odds, final score."""
    out = []
    for path in SPORTS[sport][0]:
        for d in days:
            p = dict(dates=d, limit=400)
            if sport == 'cbb': p['groups'] = 50
            for e in _get(f'{ESPN}/{path}/scoreboard', p).get('events', []):
                c = e['competitions'][0]; t = {x['homeAway']: x for x in c['competitors']}
                if 'home' not in t or 'away' not in t: continue
                h, a = t['home']['team'], t['away']['team']
                out.append(dict(id=e['id'], path=path, start=e['date'], state=e['status']['type']['state'],
                                home=h.get('displayName'), away=a.get('displayName'),
                                hn=[h.get(k) for k in ('location', 'shortDisplayName', 'displayName', 'name') if h.get(k)],
                                an=[a.get(k) for k in ('location', 'shortDisplayName', 'displayName', 'name') if a.get(k)],
                                hs=t['home'].get('score'), as_=t['away'].get('score'), odds=(c.get('odds') or [{}])[0]))
    return out


def _odds(v):
    try: return int(str(v).replace('+', ''))
    except Exception: return None


def _line(v):
    try: return float(re.sub(r'^[ou]', '', str(v)))
    except Exception: return None


def dk(g, sport):
    """DK prices from ESPN's odds block: home spread line+odds, total line+odds, moneylines (and draw for soccer)."""
    o = g['odds']; out = {}
    if 'draft' not in str((o.get('provider') or {}).get('name', '')).lower(): return out
    ps = o.get('pointSpread') or {}
    hl, ho, ao = _line(((ps.get('home') or {}).get('close') or {}).get('line')), _odds(((ps.get('home') or {}).get('close') or {}).get('odds')), _odds(((ps.get('away') or {}).get('close') or {}).get('odds'))
    if hl is not None and ho and ao: out['home_margin'] = (-hl, ho, ao)   # over = home margin > -line (home covers)
    tt = o.get('total') or {}
    tl, oo, uo = _line(((tt.get('over') or {}).get('close') or {}).get('line')), _odds(((tt.get('over') or {}).get('close') or {}).get('odds')), _odds(((tt.get('under') or {}).get('close') or {}).get('odds'))
    if tl is not None and oo and uo: out['game_total'] = (tl, oo, uo)
    ml = o.get('moneyline') or {}
    mh, ma = _odds(((ml.get('home') or {}).get('close') or {}).get('odds')), _odds(((ml.get('away') or {}).get('close') or {}).get('odds'))
    if sport == 'soc':
        mh = mh or _odds((o.get('homeTeamOdds') or {}).get('moneyLine')); ma = ma or _odds((o.get('awayTeamOdds') or {}).get('moneyLine'))
        dr = _odds((o.get('drawOdds') or {}).get('moneyLine'))
        if dr: out['draw'] = dr
    if mh and ma: out['team_win'] = (mh, ma)
    return out


def nv(o, u):
    io, iu = 1 / X_dec(o), 1 / X_dec(u); return io / (io + iu)


def X_dec(o): o = float(o); return 1 + (o / 100 if o > 0 else 100 / -o)


def kalshi_events(series):
    ev, cur = [], None
    for _ in range(10):
        p = dict(series_ticker=series, status='open', with_nested_markets='true', limit=200)
        if cur: p['cursor'] = cur
        j = _get(f'{KAL}/events', p); ev += j.get('events', []); cur = j.get('cursor')
        if not cur: break
    return ev


def _mid(m):
    try: b, a = float(m.get('yes_bid_dollars')), float(m.get('yes_ask_dollars'))
    except Exception: return None
    if not (0 < b < a <= 1) or a - b > X.MAX_SPREAD: return None
    return (a + b) / 2


def ev_date(tk):
    m = re.search(r'-(\d\d)([A-Z]{3})(\d\d)', tk)
    return dt.date(2000 + int(m.group(1)), MON[m.group(2)], int(m.group(3))) if m else None


def match(ev, games):
    """ESPN game for a Kalshi event: same ET date (or the day after), both team names fit."""
    d = ev_date(ev['event_ticker']); t = re.split(r'\s+(?:vs\.?|at|@)\s+', ev.get('title', '').split(':')[0])
    if d is None or len(t) != 2: return None
    best = None
    for g in games:
        gd = (dt.datetime.fromisoformat(g['start'].replace('Z', '+00:00')) - dt.timedelta(hours=5)).date()
        if abs((gd - d).days) > 1: continue
        s1 = max(sim(t[0], n) for n in g['an']) + max(sim(t[1], n) for n in g['hn'])
        s2 = max(sim(t[0], n) for n in g['hn']) + max(sim(t[1], n) for n in g['an'])
        s = max(s1, s2)
        if s >= 1.6 and (best is None or s > best[0]): best = (s, g)
    return best[1] if best else None


def side_of(name, g):
    h = max(sim(name, n) for n in g['hn']); a = max(sim(name, n) for n in g['an'])
    if max(h, a) < .75 or abs(h - a) < .05: return None
    return 'home' if h > a else 'away'


def fair(sport, games):
    """{(espn id, stat): curve {line: P(over)}} for spread/total; {(id, 'team_win'): {'home': p, 'away': p, 'draw': p}}."""
    ser = SPORTS[sport][1]; F = {}
    jobs = [(st, s) for st, v in ser.items() for s in (v if isinstance(v, list) else [v])]
    with ThreadPoolExecutor(6) as ex: res = list(ex.map(lambda a: (a[0], kalshi_events(a[1])), jobs))
    for st, evs in res:
        for e in evs:
            g = match(e, games)
            if not g: continue
            for m in e.get('markets', []):
                p = _mid(m)
                if p is None: continue
                ys = m.get('yes_sub_title') or ''
                if st == 'game_total' and m.get('floor_strike') is not None:
                    F.setdefault((g['id'], st), {})[float(m['floor_strike'])] = p
                elif st == 'home_margin' and m.get('floor_strike') is not None:
                    sd = side_of(re.split(r' wins by', ys)[0], g)
                    if sd == 'home': F.setdefault((g['id'], st), {})[float(m['floor_strike'])] = p
                    elif sd == 'away': F.setdefault((g['id'], st), {})[-float(m['floor_strike'])] = 1 - p
                elif st == 'team_win':
                    sd = 'draw' if ys.strip().lower() in ('tie', 'draw') else side_of(ys, g)
                    if sd: F.setdefault((g['id'], st), {})[sd] = p
    for k, v in list(F.items()):   # winner markets: strip the overround
        if k[1] == 'team_win':
            t = sum(v.values()); need = 3 if sport == 'soc' else 2
            F[k] = {s: p / t for s, p in v.items()} if len(v) == need and .9 < t < 1.1 else None
    return F


def rows(date=None, now=None):
    """Snapshot-format rows (book DK, ex_fair from Kalshi) for games not yet started, today and tomorrow."""
    now = now or dt.datetime.now(dt.timezone.utc); stamp = now.strftime('%Y-%m-%dT%H:%MZ')
    days = [(now - dt.timedelta(hours=7) + dt.timedelta(days=i)).strftime('%Y%m%d') for i in (0, 1)]
    out = []
    for sport in SPORTS:
        try:
            G = [g for g in espn_games(sport, days) if g['state'] == 'pre']
            G = [g for g in G if dt.datetime.fromisoformat(g['start'].replace('Z', '+00:00')) - now < dt.timedelta(hours=36)]
            if not G: continue
            F = fair(sport, G); n = 0
            for g in G:
                P = dk(g, sport); game = f"{g['away']} @ {g['home']}"
                base = dict(date=date, sport=sport, game=game, start=g['start'], kind='game', book='DK', use='testing', pulled=stamp,
                            two_sided=True, ex_src='Kalshi', book_nv_over=None)
                for st in ('home_margin', 'game_total'):
                    c = F.get((g['id'], st))
                    if st in P and c:
                        L, o, u = P[st]; f = X.at(c, L)
                        if f is not None:
                            out.append(dict(base, subject=f"{g['home']} (home) vs {g['away']}" if st == 'home_margin' else 'Game total',
                                            team=g['home'] if st == 'home_margin' else '', stat=st, line=L, over=o, under=u, ex_fair=round(f, 4), book_nv_over=round(nv(o, u), 4))); n += 1
                w = F.get((g['id'], 'team_win'))
                if w and 'team_win' in P:
                    for sd, o in zip(('home', 'away'), P['team_win']):
                        out.append(dict(base, subject=g[sd], team=g[sd], stat='team_win', line=0.5, over=o, under=None, ex_fair=round(w[sd], 4))); n += 1
                    if sport == 'soc' and 'draw' in P and 'draw' in w:
                        out.append(dict(base, subject='Draw', team='', stat='draw', line=0.5, over=P['draw'], under=None, ex_fair=round(w['draw'], 4))); n += 1
            print(f'gamelines {sport}: {len(G)} games, {len({k[0] for k, v in F.items() if v})} on Kalshi, {n} DK prices with a Kalshi fair')
        except Exception as e: print(f'gamelines {sport} failed: {e}')
    return out


_FIN = {}


def actual(p):
    """Graded value for one of our rows from ESPN's final score (None until final)."""
    sport = p['sport']
    if sport not in SPORTS: return None
    d0 = dt.datetime.fromisoformat(str(p['start']).replace('Z', '+00:00')) - dt.timedelta(hours=7)
    days = [(d0 + dt.timedelta(days=i)).strftime('%Y%m%d') for i in (0, 1)]
    k = (sport, tuple(days))
    if k not in _FIN: _FIN[k] = espn_games(sport, days)
    g = next((g for g in _FIN[k] if f"{g['away']} @ {g['home']}" == p['game']), None)
    if not g or g['state'] != 'post' or g['hs'] is None: return None
    h, a = float(g['hs']), float(g['as_']); st = p['stat']
    if st == 'home_margin': return h - a
    if st == 'game_total': return h + a
    if st == 'draw': return 1 if h == a else 0
    if st == 'team_win': return 1 if (h > a if p['subject'] == g['home'] else a > h) else 0
    return None


if __name__ == '__main__':
    R = rows()
    import pandas as pd, sharp
    d = pd.DataFrame(R); print(d.groupby(['sport', 'stat']).size() if len(d) else 'none')
    if len(d): print(sharp.screen(d)[['sport', 'game', 'stat', 'side', 'line', 'odds', 'fair', 'ev']].to_string())
