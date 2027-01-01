"""Jan 1 2027: cloud Sharp prices refresh (GitHub Actions in the site repo, runs with the Mac off).
Re-pulls BestBook + ESPN/Kalshi game lines, screens them (sharp.screen), and swaps only D.sharp in index.html.
Keeps the Mac's bet365 and soccer rows for games not started. Writes the flagged rows to snap/<date>/<HHMMZ>c.csv
so the Mac's grade.py can grade them (run.sh copies them into data/snap). Prints no keys.
  python3 refresh.py build   -> writes /tmp/sharp_new.json + the snapshot
  python3 refresh.py patch   -> puts /tmp/sharp_new.json into index.html (rerun after a fresh checkout if the push races)"""
import sys, os, re, json, datetime as dt
HERE = os.path.dirname(os.path.abspath(__file__)); SITE = os.path.dirname(HERE); sys.path.insert(0, HERE)
IDX = os.path.join(SITE, 'index.html'); TMP = '/tmp/sharp_new.json'
PAT = re.compile(r'const D=(.*?);\n', re.S)

def page():
    h = open(IDX).read(); m = PAT.search(h); return h, m, json.loads(m.group(1))

def build():
    import pandas as pd, sharp, bestbook, gamelines
    now = dt.datetime.now(dt.timezone.utc); date = (now - dt.timedelta(hours=6)).strftime('%Y-%m-%d')
    flat = []
    try: flat += gamelines.rows(date)
    except Exception as e: print('gamelines failed:', type(e).__name__)
    try: flat += bestbook.rows(date)
    except Exception as e: print('bestbook failed:', type(e).__name__)
    new = sharp.screen(pd.DataFrame(flat)) if flat else pd.DataFrame(columns=sharp.COLS)
    new = json.loads(new.to_json(orient='records'))
    _, _, D = page()
    keep = [r for r in D.get('sharp', []) if (r.get('book') == 'B365' or (r.get('sport') == 'soc' and r.get('kind') != 'game')) and r.get('feed') != 'bestbook'
            and pd.Timestamp(r['start']) > pd.Timestamp(now)]
    seen = {(r['sport'], r['game'], r['subject'], r['stat']) for r in new}
    keep = [r for r in keep if (r['sport'], r['game'], r['subject'], r['stat']) not in seen]
    out = sorted(new + keep, key=lambda r: -(r.get('ev') or 0))
    json.dump(dict(sharp=out, stamp=now.strftime('%Y-%m-%dT%H:%MZ')), open(TMP, 'w'))
    # snapshot for grading: only the rows behind each flag (same book, same line)
    want = {(r['sport'], r['game'], r['subject'], r['stat'], r['line'], r['book']) for r in new}
    snap = [r for r in flat if (r['sport'], r['game'], r['subject'], r['stat'], r['line'], r['book']) in want]
    if snap:
        sd = os.path.join(SITE, 'snap', date); os.makedirs(sd, exist_ok=True)
        pd.DataFrame(snap).to_csv(os.path.join(sd, now.strftime('%H%MZ') + 'c.csv'), index=False)
    print(f'cloud sharp: {len(new)} new flags, {len(keep)} kept bet365/soccer rows')

def patch():
    n = json.load(open(TMP)); h, m, D = page()
    D['sharp'] = n['sharp']; D['sharp_stamp'] = n['stamp']
    open(IDX, 'w').write(h[:m.start(1)] + json.dumps(D, separators=(',', ':')) + h[m.end(1):])
    print('patched index.html,', len(n['sharp']), 'sharp rows')

if __name__ == '__main__':
    {'build': build, 'patch': patch}[sys.argv[1]]()
