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
And market-map/data/census/zcta/{ST}.json.gz: ZIP (ZCTA) boundaries per state, from the Census 2020 cartographic
  boundary file (cb_2020_us_zcta520_500k, changes once a decade), lightly simplified, each tagged with
  "county" (the county holding most of its land), "counties" (all counties it touches) and "city" (USPS city, from ZBP).

Usage: python3 scripts/build_census.py 2023 [2022 ...]    (downloads into a temp folder, writes into the repo)
       python3 scripts/build_census.py --pop               (rebuild the population file)
       python3 scripts/build_census.py --zcta              (rebuild ZIP boundaries; needs the latest ZBP year's totals file)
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


def dp(pts, tol):
    """Douglas-Peucker simplification of a closed ring (keeps first/last)."""
    if len(pts) < 5:
        return pts
    keep = [False] * len(pts); keep[0] = keep[-1] = True
    stack = [(0, len(pts) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = pts[a], pts[b]
        dx, dy = x2 - x1, y2 - y1; L = dx * dx + dy * dy
        best, bi = -1, -1
        for i in range(a + 1, b):
            px, py = pts[i]
            if L == 0:
                d = (px - x1) ** 2 + (py - y1) ** 2
            else:
                t = max(0, min(1, ((px - x1) * dx + (py - y1) * dy) / L))
                d = (px - x1 - t * dx) ** 2 + (py - y1 - t * dy) ** 2
            if d > best:
                best, bi = d, i
        if best > tol * tol:
            keep[bi] = True; stack += [(a, bi), (bi, b)]
    out = [p for p, k in zip(pts, keep) if k]
    return out if len(out) >= 4 else pts


def ring_area(r):
    return sum((r[j][0] - r[i][0]) * (r[j][1] + r[i][1]) for i, j in zip(range(len(r)), list(range(1, len(r))) + [0])) / 2  # >0 clockwise


def read_shp(base):
    """Minimal reader for polygon shapefiles: yields (attributes, [rings])."""
    import struct
    dbf = open(base + '.dbf', 'rb').read()
    nrec, hlen, rlen = struct.unpack('<IHH', dbf[4:12])
    fields, o = [], 32
    while dbf[o] != 0x0D:
        name = dbf[o:o + 11].split(b'\0')[0].decode(); flen = dbf[o + 16]
        fields.append((name, flen)); o += 32
    shp = open(base + '.shp', 'rb').read(); pos = 100
    for n in range(nrec):
        rec = dbf[hlen + n * rlen + 1: hlen + (n + 1) * rlen]; attrs, q = {}, 0
        for name, flen in fields:
            attrs[name] = rec[q:q + flen].decode('latin-1').strip(); q += flen
        clen = struct.unpack('>I', shp[pos + 4:pos + 8])[0] * 2; body = shp[pos + 8: pos + 8 + clen]; pos += 8 + clen
        if struct.unpack('<i', body[:4])[0] != 5:
            yield attrs, []; continue
        nparts, npts = struct.unpack('<ii', body[36:44])
        parts = list(struct.unpack(f'<{nparts}i', body[44:44 + 4 * nparts])) + [npts]
        xy = struct.unpack(f'<{2 * npts}d', body[44 + 4 * nparts: 44 + 4 * nparts + 16 * npts])
        pts = list(zip(xy[0::2], xy[1::2]))
        yield attrs, [pts[parts[i]:parts[i + 1]] for i in range(nparts)]


def build_zcta(cache, tol=0.0002):
    import glob
    zdir = os.environ.get('ZCTA_DIR') or cache
    shp = glob.glob(os.path.join(zdir, 'cb_2020_us_zcta520_500k.shp'))
    rel = os.path.join(zdir, 'tab20_zcta520_county20_natl.txt')
    if not shp or not os.path.exists(rel):
        raise SystemExit('Put cb_2020_us_zcta520_500k.* (unzipped) and tab20_zcta520_county20_natl.txt in $ZCTA_DIR')
    # ZCTA -> counties, ranked by land overlap
    over = {}
    for line in open(rel, encoding='utf-8-sig'):
        c = line.rstrip('\n').split('|')
        if c[1] and c[9] and c[1] != 'GEOID_ZCTA5_20':
            over.setdefault(c[1], []).append((int(c[16] or 0) + int(c[17] or 0) / 1000, c[9]))
    # ZIP -> USPS city name (latest ZBP totals file in the cache)
    city = {}
    tot = sorted(glob.glob(os.path.join(cache, 'zbp*totals.zip')))
    if tot:
        for r in read_zip_csv(open(tot[-1], 'rb').read()):
            city[r['zip']] = (r.get('city') or '').title()
    states = {}
    abbr = {'01':'AL','02':'AK','04':'AZ','05':'AR','06':'CA','08':'CO','09':'CT','10':'DE','11':'DC','12':'FL','13':'GA','15':'HI','16':'ID','17':'IL','18':'IN','19':'IA','20':'KS','21':'KY','22':'LA','23':'ME','24':'MD','25':'MA','26':'MI','27':'MN','28':'MS','29':'MO','30':'MT','31':'NE','32':'NV','33':'NH','34':'NJ','35':'NM','36':'NY','37':'NC','38':'ND','39':'OH','40':'OK','41':'OR','42':'PA','44':'RI','45':'SC','46':'SD','47':'TN','48':'TX','49':'UT','50':'VT','51':'VA','53':'WA','54':'WV','55':'WI','56':'WY','60':'AS','66':'GU','69':'MP','72':'PR','78':'VI'}
    for attrs, rings in read_shp(shp[0][:-4]):
        z = attrs.get('ZCTA5CE20') or attrs.get('GEOID20')
        if not rings or z not in over:
            continue
        cs = [c for _, c in sorted(over[z], reverse=True)]
        polys = []
        for r in rings:
            r2 = [(round(x, 5), round(y, 5)) for x, y in dp(r, tol)]
            if ring_area(r2) > 0 or not polys:
                polys.append([r2])
            elif abs(ring_area(r2)) > 1e-6:  # skip tiny holes
                polys[-1].append(r2)
        geom = {'type': 'Polygon', 'coordinates': polys[0]} if len(polys) == 1 else {'type': 'MultiPolygon', 'coordinates': polys}
        feat = {'type': 'Feature', 'id': z, 'properties': {'ZCTA5': z, 'county': cs[0], 'counties': cs, 'city': city.get(z, '')}, 'geometry': geom}
        for st in {abbr.get(c[:2]) for c in cs} - {None}:
            states.setdefault(st, []).append(feat)
    out_dir = os.path.join(OUT, 'zcta'); os.makedirs(out_dir, exist_ok=True); total = 0
    for st, feats in sorted(states.items()):
        p = os.path.join(out_dir, f'{st}.json.gz')
        with gzip.GzipFile(p, 'wb', mtime=0) as f:
            f.write(json.dumps({'type': 'FeatureCollection', 'source': 'Census cb_2020_us_zcta520_500k', 'features': feats}, separators=(',', ':')).encode())
        total += os.path.getsize(p)
    print(f'ZIP boundaries: {sum(len(v) for v in states.values())} features in {len(states)} state files, {total / 1e6:.1f} MB')


if __name__ == '__main__':
    args = sys.argv[1:]
    if not args:
        raise SystemExit(__doc__)
    cache = os.environ.get('CBP_CACHE') or tempfile.mkdtemp(prefix='cbp-')
    for a in args:
        if a == '--pop':
            build_pop()
        elif a == '--zcta':
            build_zcta(cache)
        else:
            build_year(int(a), cache)
