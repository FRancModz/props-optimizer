"""Sharp-price screen: real prices at US books that beat a fair price built from OTHER books. No model input.
Fair price, at the SAME line: the median of the exchanges (Kalshi, Novig, ProphetX, Polymarket; exchanges.py) and Pinnacle when they have the
prop; else Pinnacle no-vig (soccer moneyline: all three outcomes); else the median no-vig of 3+ other books. PAPER.
Backtests: multibook/kalshi_bt.md (Kalshi as fair) and multibook/sharp_screen_bt.md (other books as fair: NBA -3.2%). usage: python3 sharp.py  -> scores every saved pre-game snapshot."""
import numpy as np, pandas as pd
US = {'DK', 'FD', 'MGM', 'CZR', 'ESPN', 'BR', 'B365', 'TSB', 'PB', 'BALLY', 'BWY'}      # books we would bet
NOREF = {'DK nv', 'DK line', 'KAL'}                                     # not a posted price (KAL already feeds the fair price)
MIN_EV, MAX_EV = .02, .12      # above 12% is nearly always a stale or mismatched line
COLS = ['date', 'sport', 'game', 'start', 'subject', 'team', 'kind', 'stat', 'book', 'side', 'line', 'odds', 'fair', 'ev', 'ref', 'ref_odds', 'pulled', 'feed']


def dec(o): o = float(o); return 1 + (o / 100 if o > 0 else 100 / -o)


def american(p):
    if not 0 < p < 1: return None
    return int(round(-100 * p / (1 - p))) if p >= .5 else int(round(100 * (1 - p) / p))


def screen(d):
    """d: flat rows (snapshot format), one per prop x book. Returns one row per prop: the best qualifying price."""
    if d is None or not len(d): return pd.DataFrame(columns=COLS)
    d = d[~d.book.isin(NOREF)]; out = []
    if 'feed' in d:   # Jan 1: where BestBook covers a sport (more books, exchanges + Pinnacle as fair), it replaces our other feeds there
        bb = set(d.loc[d.feed == 'bestbook', 'sport']) - {'soc'}
        d = d[(d.feed == 'bestbook') | ~d.sport.isin(bb) | (d.book == 'B365')]   # BestBook has no pregame bet365: keep ours
    d = d.assign(_l=d.line.fillna(0))
    three = {}   # soccer 3-way: Pinnacle needs home + draw + away to strip the vig
    w = d[d.stat.isin(['team_win', 'draw']) & (d.book == 'PIN') & d.over.notna()]
    for g, x in w.groupby('game'):
        x = x.drop_duplicates(['stat', 'subject'])
        if len(x) == 3 and (x.stat == 'draw').sum() == 1:
            t = sum(1 / dec(o) for o in x.over)
            if 1 < t < 1.15: three.update({(g, r.stat, r.subject): (1 / dec(r.over)) / t for r in x.itertuples()})
    for (sp, g, s, st, _), x in d.groupby(['sport', 'game', 'subject', 'stat', '_l'], dropna=False):
        x = x.drop_duplicates('book'); cand = []
        two = {r.book: r.book_nv_over for r in x.itertuples() if str(r.two_sided) == 'True' and pd.notna(r.book_nv_over)}
        for r in x.itertuples():
            if r.book not in US: continue
            xf = getattr(r, 'ex_fair', None)
            if pd.notna(xf): f, ref = float(xf), r.ex_src
            elif st in ('team_win', 'draw'):
                f, ref = three.get((g, st, s)), 'PIN'
            elif 'PIN' in two: f, ref = two['PIN'], 'PIN'
            else:
                o = [v for b, v in two.items() if b != r.book]
                f, ref = (float(np.median(o)), f'{len(o)} books') if len(o) >= 3 else (None, None)
            if f is None: continue
            for side, odds, p in (('O', r.over, f), ('U', r.under, 1 - f)):
                if pd.isna(odds) or not .15 <= p <= .85: continue
                ev = p * dec(odds) - 1
                if MIN_EV <= ev <= MAX_EV:
                    cand.append(dict(date=getattr(r, 'date', None), sport=sp, game=g, start=r.start, subject=s, team=r.team, kind=r.kind, stat=st, book=r.book,
                                     side=side, line=r.line, odds=odds, fair=p, ev=ev, ref=ref, ref_odds=american(p), pulled=getattr(r, 'pulled', None), feed=getattr(r, 'feed', None)))
        if cand: out.append(max(cand, key=lambda c: c['ev']))
    if not out: return pd.DataFrame(columns=COLS)
    o = pd.DataFrame(out).sort_values('ev', ascending=False)
    return o.drop_duplicates(['sport', 'game', 'subject', 'stat']).reset_index(drop=True)   # one line per prop


if __name__ == '__main__':
    import grade
    print(pd.read_csv(grade.SHARPF).groupby(['sport', 'ref', 'result']).size() if grade.os.path.exists(grade.SHARPF) else 'run grade.py first')
