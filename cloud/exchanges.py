"""Exchange prices as the sharp reference. Kalshi: free public API, no key (NBA / NFL / NHL player props). Novig, ProphetX and Polymarket ride along
in the Odds API call we already pay for (10 books = 1 credit per market). An exchange is never shown as a book; it only feeds the fair price.
curve = {line: P(over)} from tight two-sided quotes; a book line between two rungs is interpolated on the probit scale, never outside them."""
import os, time, datetime as dt, numpy as np, pandas as pd, requests
from concurrent.futures import ThreadPoolExecutor
from scipy.stats import norm
HERE = os.path.dirname(os.path.abspath(__file__)); K = 'https://api.elections.kalshi.com/trade-api/v2'
EX = {'novig': 'Novig', 'prophetx': 'ProphetX', 'polymarket': 'Polymarket'}
SERIES = dict(nba=dict(KXNBAPTS='pts', KXNBAREB='reb', KXNBAAST='ast', KXNBA3PT='fg3', KXNBAPRA='pra', KXNBASTL='stl', KXNBABLK='blk', KXNBASTOCK='stocks'),
              nfl=dict(KXNFLRECYDS='rec_yds', KXNFLREC='receptions', KXNFLRSHYDS='rush_yds', KXNFLRSHATT='carries', KXNFLPASSYDS='pass_yds', KXNFLPASSATT='pass_att', KXNFLPASSCOMP='completions'),
              nhl=dict(KXNHLPTS='pts'))
MAX_SPREAD = .04
MAX_GAP_MIN = 75      # a book price and an exchange price further apart in time than this are not compared


def _series(a):
    sport, ser, stat = a; out, cur = [], None
    for _ in range(6):
        j = None
        for i in range(4):
            try:
                r = requests.get(f'{K}/markets', params=dict(series_ticker=ser, status='open', limit=1000, **({'cursor': cur} if cur else {})), timeout=40)
                if r.status_code == 200: j = r.json(); break
            except requests.RequestException: pass
            time.sleep(1 + i)
        if not j: break
        for m in j.get('markets', []):
            try: day = dt.datetime.strptime(m['event_ticker'].split('-')[1][:7], '%y%b%d').date().isoformat()
            except Exception: continue
            if m.get('floor_strike') is None: continue
            out.append(dict(sport=sport, stat=stat, day=day, event=m['event_ticker'], player=m['title'].split(':')[0], line=float(m['floor_strike']),
                            bid=float(m.get('yes_bid_dollars') or 0), ask=float(m.get('yes_ask_dollars') or 1), vol=m.get('volume_fp')))
        cur = j.get('cursor')
        if not cur: break
    return out


def kalshi(sports, date):
    """Every open Kalshi player-prop quote; also logged to data/kalshi/<date>/ so it can be backtested later."""
    J = [(s, a, b) for s in sports if s in SERIES for a, b in SERIES[s].items()]
    if not J: return pd.DataFrame()
    with ThreadPoolExecutor(4) as ex: d = pd.DataFrame([x for r in ex.map(_series, J) for x in r])
    if len(d):
        p = f'{HERE}/data/kalshi/{date}'; os.makedirs(p, exist_ok=True)
        d.to_csv(f"{p}/{dt.datetime.now(dt.timezone.utc).strftime('%H%MZ')}.csv.gz", index=False)
    return d


class Ref:
    """(sport, ET day, player key, stat) -> [(source, quote time, curve)]"""
    def __init__(self, nm, key2): self.nm, self.key2, self.c, self.own, self.q = nm, key2, {}, {}, {}

    def _add(self, sport, day, player, stat, src, t, curve):
        if not curve: return
        full = self.nm(player)
        for k in {full, 'k2:' + self.key2(player)}:
            kk = (sport, day, k, stat, src)
            if self.own.setdefault(kk, full) != full: self.c[kk] = None; continue    # two players share an initial + last name
            self.c[kk] = (t, curve)

    def add_kalshi(self, d, now):
        if not len(d): return
        d = d[(d.ask - d.bid > 0) & (d.ask - d.bid <= MAX_SPREAD + 1e-9) & (d.bid > .02) & (d.ask < .98)]
        for (sp, day, pl, st), x in d.groupby(['sport', 'day', 'player', 'stat']):
            self._add(sp, day, pl, st, 'Kalshi', now, dict(zip(x.line, (x.bid + x.ask) / 2)))
            m = x.iloc[((x.bid + x.ask) / 2 - .5).abs().values.argmin()]
            if .2 <= (m.bid + m.ask) / 2 <= .8: self.q[(sp, day, self.nm(pl), st)] = (float(m.line), float(m.bid), float(m.ask))

    def curve(self, sport, start, player, stat):
        v = self.c.get((sport, et_day(start), self.nm(player), stat, 'Kalshi')) or self.c.get((sport, et_day(start), 'k2:' + self.key2(player), stat, 'Kalshi'))
        return v[1] if v else None

    def quote(self, sport, start, player, stat):
        """Kalshi's rung nearest 50%: (line, cost of Yes, cost of No), taker fee included."""
        v = self.q.get((sport, et_day(start), self.nm(player), stat))
        if not v: return None
        L, b, a = v; fee = lambda p: .07 * p * (1 - p)
        return L, a + fee(a), (1 - b) + fee(b)

    def normal(self, sport, start, player, stat):
        """(mean, sd) of the normal curve that fits Kalshi's rungs; None without 2+ rungs."""
        c = self.curve(sport, start, player, stat)
        c = {k: p for k, p in (c or {}).items() if .08 <= p <= .92}
        if len(c) < 2: return None
        s, i = np.polyfit([norm.ppf(1 - p) for p in c.values()], list(c), 1)
        return (float(i), float(s)) if s > 0 else None

    def add_odds(self, sport, X):
        """X: Odds API player rows (book, stat, player, side, line, odds, start, pulled)."""
        imp = lambda o: 100 / (o + 100) if o > 0 else -o / (-o + 100)
        for (bk, pl, st), x in X.groupby(['book', 'player', 'stat']):
            cv = {}
            for L, y in x.groupby('line'):
                o, u = y[y.side == 'O'].odds, y[y.side == 'U'].odds
                if len(o) and len(u):
                    a, b = imp(float(o.iloc[0])), imp(float(u.iloc[0]))
                    if .995 <= a + b <= 1.05: cv[float(L)] = a / (a + b)
            if x.pulled.notna().any():
                self._add(sport, et_day(x.start.iloc[0]), pl, st, EX[bk], pd.Timestamp(x.pulled.dropna().iloc[0]), cv)

    def fair(self, sport, start, player, stat, line, pulled, extra=()):
        """Median exchange P(over) at this line from quotes taken near the book's own pull time. extra = [(name, p)] e.g. Pinnacle no-vig."""
        got = list(extra); day = et_day(start); t0 = pd.Timestamp(pulled) if pulled else None
        for src in ['Kalshi', *EX.values()]:
            v = self.c.get((sport, day, self.nm(player), stat, src)) or self.c.get((sport, day, 'k2:' + self.key2(player), stat, src))
            if not v or t0 is None or abs((v[0] - t0).total_seconds()) > MAX_GAP_MIN * 60: continue
            p = at(v[1], float(line))
            if p is not None: got.append((src, p))
        if not got: return None, None
        return float(np.median([p for _, p in got])), ' + '.join(s for s, _ in got)


def et_day(s):
    t = pd.Timestamp(s); t = t.tz_localize('UTC') if t.tzinfo is None else t
    return t.tz_convert('America/New_York').date().isoformat()


def at(curve, L):
    for k, p in curve.items():
        if abs(k - L) < .01: return float(p)
    lo, hi = [k for k in curve if k < L], [k for k in curve if k > L]
    if not lo or not hi: return None
    a, b = max(lo), min(hi); pa, pb = curve[a], curve[b]
    if pb > pa + .01: return None      # crossed rungs: stale quote
    w = (L - a) / (b - a)
    return float(norm.cdf((1 - w) * norm.ppf(pa) + w * norm.ppf(pb)))
