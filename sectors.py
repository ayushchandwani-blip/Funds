"""Sector P/E history from NSE's daily index file, sampled weekly and cached in docs/pe_history.csv."""
import csv, io, os, re, statistics as st, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta

SECTORS = {"Nifty 50": "Market (Nifty 50)", "Nifty Bank": "Banks", "Nifty PSU Bank": "PSU banks",
  "Nifty Financial Services": "Financial services", "Nifty IT": "Technology", "Nifty Healthcare Index": "Healthcare",
  "Nifty Pharma": "Pharma", "Nifty India Defence": "Defence", "Nifty FMCG": "Consumer staples",
  "Nifty Consumer Durables": "Consumer durables", "Nifty India Consumption": "Consumption", "Nifty Auto": "Automobiles",
  "Nifty Metal": "Metals", "Nifty Realty": "Real estate", "Nifty Energy": "Energy", "Nifty Oil & Gas": "Oil and gas",
  "Nifty Infrastructure": "Infrastructure", "Nifty Media": "Media"}
norm = lambda s: re.sub(r" index$", "", s.strip().lower().replace("cnx", "nifty"))
KEYS = {norm(k): v for k, v in SECTORS.items()}
CACHE = "docs/pe_history.csv"

def day(d):
    url = f"https://archives.nseindia.com/content/indices/ind_close_all_{d:%d%m%Y}.csv"
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
        text = urllib.request.urlopen(req, timeout=20).read().decode("utf-8-sig", "replace")
        out = []
        for r in csv.DictReader(io.StringIO(text)):
            name = KEYS.get(norm(r.get("Index Name", "")))
            try: pe = float(r["P/E"])
            except (KeyError, ValueError): continue
            if name and pe > 0: out.append((str(d), name, pe))
        return out
    except Exception: return []

def week(d):
    for back in range(3):  # holiday: try the day before
        rows = day(d - timedelta(back))
        if rows: return rows
    return []

def build():
    rows = []
    if os.path.exists(CACHE):
        rows = [(r[0], r[1], float(r[2])) for r in csv.reader(open(CACHE))]
    have = {datetime.strptime(r[0], "%Y-%m-%d").date().isocalendar()[:2] for r in rows}
    today = date.today(); wed = today - timedelta((today.weekday() - 2) % 7)
    need = [w for i in range(523) if (w := wed - timedelta(7*i)).isocalendar()[:2] not in have]
    with ThreadPoolExecutor(6) as ex:
        for got in ex.map(week, need): rows += got
    for i in range(7):  # latest trading day
        got = day(today - timedelta(i))
        if got: rows += got; break
    rows = sorted(set(rows))
    os.makedirs("docs", exist_ok=True)
    csv.writer(open(CACHE, "w", newline="")).writerows(rows)
    out = []
    for name in SECTORS.values():
        s = [(datetime.strptime(d, "%Y-%m-%d").date(), p) for d, n, p in rows if n == name]
        if not s: continue
        last, now = s[-1]
        def window(years, fn):
            cut = last - timedelta(int(365.25*years))
            if s[0][0] > cut + timedelta(60): return None  # not enough history
            return round(fn([p for d, p in s if d >= cut]), 2)
        out.append({"name": name, "date": str(last), "now": now,
                    "avg": [window(y, st.mean) for y in (1, 3, 5, 10)],
                    "med": [window(y, st.median) for y in (5, 10)]})
    print("Sector P/E:", len(out), "sectors,", len(rows), "data points")
    return out

# holdings industry (keyword) -> sector above, used to value a fund's portfolio
INDUSTRY = [(r"bank", "Banks"), (r"financ|capital market|insurance", "Financial services"), (r"software|\bit\b", "Technology"),
  (r"pharma|biotech", "Pharma"), (r"health", "Healthcare"), (r"defen[cs]e", "Defence"), (r"auto", "Automobiles"),
  (r"consumer durable", "Consumer durables"), (r"fmcg|food|beverage|personal|household|tobacco|agricultur", "Consumer staples"),
  (r"metal|mining|steel", "Metals"), (r"realty|real estate", "Real estate"), (r"petroleum|oil|gas", "Oil and gas"),
  (r"power", "Energy"), (r"construction|cement|transport infra", "Infrastructure"), (r"media|entertainment", "Media")]

class Lookup(dict):
    """Manual sector_pe.csv entries first; otherwise the NSE sector's P/E and 5-year median."""
    def __init__(self, manual, sectors):
        super().__init__({k: v for k, v in manual.items() if all(v)})
        self.nse = {x["name"]: (x["now"], x["med"][0]) for x in sectors}
    def get(self, key, default=None):
        if key in self: return self[key]
        name = next((n for pattern, n in INDUSTRY if re.search(pattern, key)), None)
        return self.nse.get(name, default)
