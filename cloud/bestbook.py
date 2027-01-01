"""BestBook API (paid by Dan, Jan 1 2027): pregame prices from ~30 US books and exchanges, matched line by line.
Used for the Sharp prices tab: NBA, NFL, NHL, college basketball and college football player props and game lines.
Fair price = median no-vig of the exchanges (Kalshi, Novig, ProphetX, Polymarket: both sides quoted, combined asks <= 1.04)
and Pinnacle (both sides), at the SAME line. Book prices: the US/Canadian books in BOOKS. Rows come out in snapshot format
(feed='bestbook') for sharp.screen; grade.py grades them from ESPN box scores (actual()).
Key: betting-model/.bestbook_key (never printed). Terms: use in our own tools and product; do not pass the feed on as data.
bet365 is in-play only on BestBook, so it is not here. No soccer on BestBook (soccer stays on gamelines.py / API-Sports)."""
import os, re, datetime as dt, statistics, requests
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
KEYF = os.path.join(os.path.dirname(HERE), '.bestbook_key')
API = 'https://api.bestbook.app/v2'
ESPN = 'https://site.api.espn.com/apis/site/v2/sports'
LEAGUES = dict(nba='nba', nfl='nfl', nhl='nhl', cbb='cbb', cfb='ncaaf')          # BestBook league -> our sport code
ESPN_PATH = dict(nba='basketball/nba', nfl='football/nfl', nhl='hockey/nhl', cbb='basketball/mens-college-basketball',
                 ncaaf='football/college-football')
BOOKS = dict(dk='DK', fd='FD', mgm='MGM', brs='BR', tsb='TSB', pb='PB', bally='BALLY', bwy='BWY')   # Jan 1: Dan doesn't want Hard Rock, betPARX, Unibet, Fanatics
EXCH = dict(kalshi='Kalshi', novig='Novig', px='ProphetX', polymarket='Polymarket')
TYPES = dict(   # BestBook market type -> our stat
    spread='home_margin', total='game_total', moneyline='team_win',
    player_points='pts', player_rebounds='reb', player_assists='ast', player_threes='fg3', player_points_rebounds_assists='pra',
    player_steals='stl', player_blocks='blk', player_steals_blocks='stocks', player_points_rebounds='pr', player_points_assists='pa',
    player_rebounds_assists='ra',
    player_pass_yds='pass_yds', player_pass_completions='completions', player_pass_attempts='pass_att', player_rush_yds='rush_yds',
    player_rush_attempts='carries', player_rec_yds='rec_yds', player_receptions='receptions', player_rush_rec_yds='rush_rec_yds',
    player_tackles_assists='tackles',
    player_goals='goals', player_shots_on_goal='sog', player_saves='saves', player_blocked_shots='blocked')
MAX_WIDE = .04


def key():
    if os.environ.get('BESTBOOK_KEY'): return os.environ['BESTBOOK_KEY'].strip()   # cloud refresh (GitHub secret)
    return open(KEYF).read().strip() if os.path.exists(KEYF) else None


def _get(path, **q):
    k = key()
    if not k: return {}
    for _ in range(3):
        try:
            r = requests.get(API + path, headers={'Authorization': f'Bearer {k}'}, params=q, timeout=60)
            if r.status_code == 429: import time; time.sleep(float(r.headers.get('Retry-After', 2))); continue
            if r.ok: return r.json()
            print('bestbook', path.split('/')[1], r.status_code); return {}
        except Exception: pass
    return {}


def _dec(a): a = float(a); return 1 + (a / 100 if a > 0 else 100 / -a)


def _am(p):
    if not 0 < p < 1: return None
    return int(round(-100 * p / (1 - p))) if p >= .5 else int(round(100 * (1 - p) / p))


def fair(prices):
    """Median no-vig P(yes) across exchanges (both sides, combined asks <= 1 + MAX_WIDE) and Pinnacle (both sides)."""
    by = {}
    for p in prices: by.setdefault(p['book'], {})[p['side']] = p
    v, src = [], []
    for b, nm in list(EXCH.items()) + [('pin', 'Pinnacle')]:
        s = by.get(b, {})
        if 'yes' not in s or 'no' not in s: continue
        if b == 'pin':
            if 'american' not in s['yes'] or 'american' not in s['no']: continue
            y, n = 1 / _dec(s['yes']['american']), 1 / _dec(s['no']['american'])
            if not 1 < y + n < 1.1: continue
            v.append(y / (y + n))
        else:
            y, n = s['yes'].get('prob'), s['no'].get('prob')
            if y is None or n is None or not 1 <= y + n <= 1 + MAX_WIDE: continue
            v.append((y + 1 - n) / 2)
        src.append(nm)
    if not v: return None, None
    src = sorted(src, key=lambda s: (s != 'Pinnacle', s))
    return float(statistics.median(v)), ' + '.join(src)


def events(now):
    out = []
    for lg, sp in LEAGUES.items():
        j = _get('/events', league=lg)
        if not j.get('live', False): print(f'bestbook {lg}: feed not live, skipped'); continue
        for e in j.get('events', []):
            st = e.get('start')
            if not st: continue
            t = dt.datetime.fromisoformat(st.replace('Z', '+00:00'))
            if now < t < now + dt.timedelta(hours=30): out.append((sp, e))
    return out


def rows(date=None, now=None):
    """Snapshot-format rows: one per (line, bettable book) where the line also has a fair price."""
    now = now or dt.datetime.now(dt.timezone.utc); stamp = now.strftime('%Y-%m-%dT%H:%MZ')
    if not key(): return []
    E = events(now); types = ','.join(TYPES); books = ','.join(list(BOOKS) + list(EXCH) + ['pin'])
    with ThreadPoolExecutor(4) as ex:
        res = list(ex.map(lambda se: (se, _get(f"/events/{se[1]['id']}/lines", types=types, books=books)), E))
    out, n = [], {}
    for (sp, e), j in res:
        if not j.get('live', True): continue
        home, away = e['home'], e['away']; game = f"{away['name']} @ {home['name']}"
        base = dict(date=date, sport=sp, game=game, start=e['start'], use='testing', pulled=stamp, two_sided=True, feed='bestbook')
        for l in j.get('lines', []):
            if l.get('period') != 'full' or l['type'] not in TYPES: continue
            f, src = fair(l.get('prices', []))
            if f is None: continue
            st = TYPES[l['type']]; by = {}
            for p in l['prices']:
                if p['book'] in BOOKS and 'american' in p: by.setdefault(p['book'], {})[p['side']] = p['american']
            if not by: continue
            flip = False
            if st == 'home_margin':    # 'team L' covers: home team -> home margin > -L; away team -> home margin < L
                if l.get('team') == home['id']: L = -float(l['line'])
                elif l.get('team') == away['id']: L, flip = float(l['line']), True
                else: continue
                kw = dict(kind='game', subject=f"{home['name']} (home) vs {away['name']}", team=home['name'], stat=st, line=L)
            elif st == 'game_total':
                kw = dict(kind='game', subject='Game total', team='', stat=st, line=float(l['line']))
            elif st == 'team_win':     # one row per team, yes = first outcome's team
                t1 = (l.get('outcomes') or [{}])[0].get('name')
                yes_t, no_t = (home, away) if t1 == home['id'] else (away, home) if t1 == away['id'] else (None, None)
                if not yes_t: continue
                for b, s in by.items():
                    for side, t, p in (('yes', yes_t, f), ('no', no_t, 1 - f)):
                        if side in s:
                            out.append(dict(base, kind='game', subject=t['name'], team=t['name'], stat='team_win', line=0.5, book=BOOKS[b],
                                            over=s[side], under=None, ex_fair=round(p, 4), ex_src=src, book_nv_over=None))
                n[sp] = n.get(sp, 0) + 1
                continue
            else:
                pl = l.get('player') or {}
                if not pl.get('name'): continue
                kw = dict(kind='player', subject=pl['name'], team=pl.get('team', ''), stat=st, line=float(l['line']))
            for b, s in by.items():
                o, u = s.get('yes'), s.get('no')
                if flip: o, u = u, s.get('yes')
                out.append(dict(base, **kw, book=BOOKS[b], over=o, under=u, ex_fair=round(1 - f if flip else f, 4), ex_src=src,
                                book_nv_over=None))
            n[sp] = n.get(sp, 0) + 1
    print('bestbook:', ', '.join(f'{s} {k} lines with a fair price' for s, k in sorted(n.items())) or 'nothing', f'({len(E)} games)')
    return out


# ------------------------------------------------------------------ grading from ESPN
_SB, _BX = {}, {}


def _espn_event(sport, game, start):
    import gamelines as G
    d0 = dt.datetime.fromisoformat(str(start).replace('Z', '+00:00')) - dt.timedelta(hours=7)
    days = [(d0 + dt.timedelta(days=i)).strftime('%Y%m%d') for i in (0, 1)]
    k = (sport, tuple(days))
    if k not in _SB:
        ev = []
        for d in days:
            p = dict(dates=d, limit=400)
            if sport == 'cbb': p['groups'] = 50
            if sport == 'ncaaf': p['groups'] = 80
            try: ev += requests.get(f'{ESPN}/{ESPN_PATH[sport]}/scoreboard', params=p, timeout=30).json().get('events', [])
            except Exception: pass
        _SB[k] = ev
    away, home = game.split(' @ ', 1); best = None
    for e in _SB[k]:
        c = e['competitions'][0]; t = {x['homeAway']: x['team'] for x in c['competitors']}
        if 'home' not in t: continue
        s = max(G.sim(home, t['home'].get(x, '') or '') for x in ('displayName', 'shortDisplayName', 'location')) + \
            max(G.sim(away, t['away'].get(x, '') or '') for x in ('displayName', 'shortDisplayName', 'location'))
        if s >= 1.6 and (best is None or s > best[0]): best = (s, e)
    return best[1] if best else None


def _box(sport, eid):
    if eid not in _BX:
        try: _BX[eid] = requests.get(f'{ESPN}/{ESPN_PATH[sport]}/summary', params=dict(event=eid), timeout=30).json()
        except Exception: _BX[eid] = {}
    return _BX[eid]


def _nm(s): return re.sub(r'[^a-z]', '', re.sub(r'\b(jr|sr|ii|iii|iv)\b\.?', '', s.lower()))


def _player_stats(j, name):
    """{label: value} for a player across every ESPN box-score table (labels prefixed by table name)."""
    out = {}
    for tm in (j.get('boxscore') or {}).get('players', []):
        for tab in tm.get('statistics', []):
            lab = tab.get('labels') or []; nm_ = (tab.get('name') or '').lower()
            for a in tab.get('athletes', []):
                if _nm(a['athlete'].get('displayName', '')) != _nm(name): continue
                if not a.get('stats'): continue
                for k, v in zip(lab, a['stats']): out[f'{nm_}:{k}'] = v; out.setdefault(k, v)
    return out


def _num(v, i=0):
    try: return float(re.split(r'[-/]', str(v))[i])
    except Exception: return None


def actual(p):
    sport, st = p['sport'], p['stat']
    if sport not in ESPN_PATH: return None
    e = _espn_event(sport, p['game'], p['start'])
    if not e or e['status']['type']['state'] != 'post': return None
    c = {x['homeAway']: x for x in e['competitions'][0]['competitors']}
    h, a = float(c['home']['score']), float(c['away']['score'])
    if st == 'home_margin': return h - a
    if st == 'game_total': return h + a
    if st == 'team_win':
        import gamelines as G
        is_home = G.sim(p['subject'], c['home']['team'].get('displayName', '')) >= G.sim(p['subject'], c['away']['team'].get('displayName', ''))
        return 1 if (h > a if is_home else a > h) else 0
    s = _player_stats(_box(sport, e['id']), p['subject'])
    if not s: return None   # did not play: void
    g = lambda *ks: next((s[k] for k in ks if k in s), None)
    if sport in ('nba', 'cbb'):
        P, R, A = _num(g('PTS')), _num(g('REB')), _num(g('AST'))
        v = dict(pts=P, reb=R, ast=A, fg3=_num(g('3PT')), stl=_num(g('STL')), blk=_num(g('BLK')))
        if None not in (P, R, A): v.update(pra=P + R + A, pr=P + R, pa=P + A, ra=R + A)
        if v['stl'] is not None and v['blk'] is not None: v['stocks'] = v['stl'] + v['blk']
        return v.get(st)
    if sport in ('nfl', 'ncaaf'):
        v = dict(pass_yds=_num(g('passing:YDS')), completions=_num(g('passing:C/ATT'), 0), pass_att=_num(g('passing:C/ATT'), 1),
                 rush_yds=_num(g('rushing:YDS')), carries=_num(g('rushing:CAR')), rec_yds=_num(g('receiving:YDS')),
                 receptions=_num(g('receiving:REC')), tackles=_num(g('defensive:TOT')))
        if st == 'rush_rec_yds':
            r, c_ = v['rush_yds'], v['rec_yds']
            return None if r is None and c_ is None else (r or 0) + (c_ or 0)
        val = v.get(st)
        if val is None and st in ('rush_yds', 'carries', 'rec_yds', 'receptions', 'tackles'): return 0.0   # played, no entry in that table
        return val
    if sport == 'nhl':
        v = dict(goals=_num(g('G')), sog=_num(g('S', 'SOG')), saves=_num(g('SV')), blocked=_num(g('BS')))
        A_ = _num(g('A'))
        if v['goals'] is not None and A_ is not None: v['pts'], v['ast'] = v['goals'] + A_, A_
        return v.get(st)
    return None


if __name__ == '__main__':
    import pandas as pd, sharp
    d = pd.DataFrame(rows())
    if len(d):
        print(d.groupby(['sport', 'kind']).size(), d.book.value_counts().to_dict())
        s = sharp.screen(d); print(len(s)); print(s[['sport', 'subject', 'stat', 'side', 'line', 'book', 'odds', 'fair', 'ev', 'ref']].head(30).to_string())
