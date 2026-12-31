#!/usr/bin/env python3
"""Build the market map's stored Census data, so the map never waits on the live Census API.

Source: Census ZIP Code Business Patterns bulk files (zbpYYdetail.zip + zbpYYtotals.zip), published once a year.
Output: market-map/data/census/zbp/{YEAR}/{ST}.json.gz, one file per state per year:
  {"year":2023,"state":"CA","z":{"90012":{"00":[est,emp,pay,s210,...,s260], "72":[est,s210,...,s260], ...}}}
  - Industry keys are NAICS codes with the dashes/slashes removed ("72", "722", "722511"),
    plus the API's combined sectors "31-33", "44-45", "48-49".
  - Size classes in order: 210 (1-4), 220 (5-9), 230 (10-19), 241 (20-49), 242 (50-99),
    251 (100-249), 252 (250-499), 254 (500-999), 260 (1,000+). "N" (not available) is stored as 0.
  - "00" (all industries) also carries employees and annual payroll in dollars, from the totals file.
And market-map/data/census/zcta-pop.json.gz: ACS 5-year population by ZCTA (the map's per-1,000-residents metric).

Usage: python3 scripts/build_census.py 2023 [2022 ...]    (downloads into a temp folder, writes into the repo)
       python3 scripts/build_census.py --pop               (rebuild the population file)
"""
import csv, gzip, io, json, os, sys, tempfile, time, urllib.request, zipfile

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, 'market-map', 'data', 'census')
COMBINED = {'31': '31-33', '32': '31-33', '33': '31-33', '44': '44-45', '45': '44-45', '48': '48-49', '49': '48-49'}


def num(v):
    try:
        return int(v)
    except (TypeError, ValueError):
        return 0


def fetch(url, tries=5):
    for t in range(tries):
        try:
            with urllib.request.urlopen(url, timeout=120) as r:
                return r.read()
        except Exception as e:  # Census servers are flaky: back off and retry
            print(f'  retry {t + 1}: {e}', file=sys.stderr)
            time.sleep(3 * (t + 1))
    raise SystemExit(f'Could not download {url}')


def read_zip_csv(data):
    z = zipfile.ZipFile(io.BytesIO(data))
    name = [n for n in z.namelist() if n.endswith('.txt')][0]
    rd = csv.reader(io.TextIOWrapper(z.open(name), encoding='latin-1'))
    head = [h.strip().lower() for h in next(rd)]
    for row in rd:
        yield dict(zip(head, row))


def build_year(year, cache):
    yy = str(year)[2:]
    base = f'https://www2.census.gov/programs-surveys/cbp/datasets/{year}/zbp{yy}'
    def get(kind):
        p = os.path.join(cache, f'zbp{yy}{kind}.zip')
        if not os.path.exists(p):
            print(f'Downloading zbp{yy}{kind}.zip ...')
            open(p, 'wb').write(fetch(f'{base}{kind}.zip'))
        return open(p, 'rb').read()

    states = {}  # ST -> zip -> naics -> list
    def slot(st, z):
        return states.setdefault(st, {}).setdefault(z, {})

    zip_state = {}
    for r in read_zip_csv(get('totals')):
        z, st = r['zip'], (r.get('stabbr') or '').strip()
        if not st:
            continue
        zip_state[z] = st
        slot(st, z)['00'] = [num(r['est']), num(r['emp']), num(r['ap']) * 1000] + [0] * 9

    size_cols = None
    for r in read_zip_csv(get('detail')):
        if size_cols is None:  # the 9 size-class columns right after 'est' (names vary by year)
            keys = list(r.keys())
            size_cols = keys[keys.index('est') + 1: keys.index('est') + 10]
        z = r['zip']
        st = (r.get('stabbr') or '').strip() or zip_state.get(z)
        if not st:
            continue
        code = r['naics'].strip('-/')
        sizes = [num(r[c]) for c in size_cols]
        d = slot(st, z)
        if code == '':
            tot = d.setdefault('00', [num(r['est']), 0, 0] + [0] * 9)
            tot[3:] = sizes
            continue
        d[code] = [num(r['est'])] + sizes
        if code in COMBINED:  # API-style combined sectors
            k = COMBINED[code]
            acc = d.setdefault(k, [0] * 10)
            for i, v in enumerate([num(r['est'])] + sizes):
                acc[i] += v

    out_dir = os.path.join(OUT, 'zbp', str(year))
    os.makedirs(out_dir, exist_ok=True)
    total = 0
    for st, zips in sorted(states.items()):
        body = json.dumps({'year': year, 'state': st, 'z': zips}, separators=(',', ':')).encode()
        p = os.path.join(out_dir, f'{st}.json.gz')
        with gzip.GzipFile(p, 'wb', mtime=0) as f:
            f.write(body)
        total += os.path.getsize(p)
    print(f'{year}: {len(states)} state files, {total / 1e6:.1f} MB')


def build_pop():
    url = 'https://api.census.gov/data/2023/acs/acs5?get=B01003_001E&for=zip%20code%20tabulation%20area:*'
    key = os.environ.get('CENSUS_KEY')
    if key:
        url += '&key=' + key
    rows = json.loads(fetch(url))
    h = rows[0]
    iz, iv = next(i for i, x in enumerate(h) if 'zip' in x), h.index('B01003_001E')
    pop = {r[iz]: num(r[iv]) for r in rows[1:]}
    os.makedirs(OUT, exist_ok=True)
    with gzip.GzipFile(os.path.join(OUT, 'zcta-pop.json.gz'), 'wb', mtime=0) as f:
        f.write(json.dumps({'source': 'ACS 2023 5-year B01003_001E', 'pop': pop}, separators=(',', ':')).encode())
    print(f'population: {len(pop)} ZCTAs')


if __name__ == '__main__':
    args = sys.argv[1:]
    if not args:
        raise SystemExit(__doc__)
    cache = os.environ.get('CBP_CACHE') or tempfile.mkdtemp(prefix='cbp-')
    for a in args:
        if a == '--pop':
            build_pop()
        else:
            build_year(int(a), cache)
