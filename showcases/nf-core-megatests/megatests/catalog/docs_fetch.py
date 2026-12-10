"""Politely fetch https://nf-co.re/<pipeline>/<version>/docs/output for each needed version; cache gzip HTML."""
import csv, gzip, os, sys, time, urllib.request, concurrent.futures as cf
HERE = os.environ.get("SHOWCASE_CATALOG") or os.path.dirname(os.path.abspath(__file__))  # where this stage keeps its tables
CACHE = os.path.join(HERE, 'cache', 'docs_output')
os.makedirs(CACHE, exist_ok=True)
rows = list(csv.DictReader(open(sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, 'doc_versions_to_fetch.csv'))))
UA = 'Mozilla/5.0 (compatible; catalog-mapper/0.1)'

def fetch(r):
    p, v = r['pipeline'], r['doc_version']
    fn = os.path.join(CACHE, f'{p}__{v}.html.gz')
    if os.path.exists(fn) or os.path.exists(fn + '.err'):
        return p, v, 'cached'
    url = f'https://nf-co.re/{p}/{v}/docs/output'
    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={'User-Agent': UA})
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = resp.read()
            with gzip.open(fn, 'wb') as f:
                f.write(body)
            time.sleep(0.5)
            return p, v, 'ok'
        except urllib.error.HTTPError as e:
            if e.code == 404:
                open(fn + '.err', 'w').write(f'{e.code}\n'); time.sleep(0.5)
                return p, v, '404'
            time.sleep(3 * (attempt + 1))
        except Exception:
            time.sleep(3 * (attempt + 1))
    open(fn + '.err', 'w').write('fail\n')
    return p, v, 'fail'

with cf.ThreadPoolExecutor(2) as ex:
    for i, res in enumerate(ex.map(fetch, rows)):
        if res[2] != 'cached' or i % 100 == 0:
            print(i, *res, flush=True)
