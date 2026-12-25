import bisect, csv, html, json, math, os, statistics as st, urllib.parse, urllib.request
from datetime import date, datetime, timedelta

CFG = json.load(open("config.json"))
RF = CFG["risk_free_pct"] / 100
WINDOWS = [("1M",30),("3M",91),("6M",182),("1Y",365),("3Y",1095),("5Y",1826)]
E = lambda s: html.escape(str(s))

def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    return json.load(urllib.request.urlopen(req, timeout=60))

def nav(code):
    j = get(f"https://api.mfapi.in/mf/{code}")
    s = {datetime.strptime(r["date"], "%d-%m-%Y").date(): float(r["nav"]) for r in j["data"] if float(r["nav"]) > 0}
    return j["meta"]["scheme_name"], s

def rolling(s, days):
    """Return on every end date; annualised above 1 year."""
    d = sorted(s); out = {}
    for end in d:
        i = bisect.bisect_right(d, end - timedelta(days)) - 1
        if i < 0: continue
        r = s[end] / s[d[i]]
        out[end] = r ** (365 / days) - 1 if days > 365 else r - 1
    return out

def ratios(f, b):
    last = max(f.keys() & b.keys())
    d = sorted(x for x in f.keys() & b.keys() if x >= last - timedelta(365 * CFG["ratio_years"]))
    fr = [f[y]/f[x]-1 for x, y in zip(d, d[1:])]
    br = [b[y]/b[x]-1 for x, y in zip(d, d[1:])]
    n = 252; rfd = RF / n
    mf, mb = st.mean(fr) * n, st.mean(br) * n
    beta = st.covariance(fr, br) / st.variance(br)
    down = math.sqrt(st.mean(min(0, r - rfd) ** 2 for r in fr) * n)
    te = st.stdev(a - c for a, c in zip(fr, br)) * math.sqrt(n)
    return [("Sharpe", f"{(mf-RF)/(st.stdev(fr)*math.sqrt(n)):.2f}"),
            ("Sortino", f"{(mf-RF)/down:.2f}"),
            ("Treynor", pct((mf-RF)/beta)),
            ("Alpha (Jensen)", pct(mf - (RF + beta*(mb-RF)))),
            ("Beta", f"{beta:.2f}"),
            ("Tracking error", pct(te)),
            ("Information ratio", f"{(mf-mb)/te:.2f}" if te else "n/a")]

def pct(x): return "n/a" if x is None else f"{x*100:.2f}%"

def table(head, rows):
    h = "".join(f"<th>{E(c)}</th>" for c in head)
    r = "".join("<tr>" + "".join(f"<td>{E(c)}</td>" for c in row) + "</tr>" for row in rows)
    return f"<div class=scroll><table><tr>{h}</tr>{r}</table></div>"

def chart(a, b):
    d = sorted(a.keys() & b.keys())[-1260::5]
    if len(d) < 2: return "<p>Not enough history for a rolling chart.</p>"
    v = [a[x] for x in d] + [b[x] for x in d]
    lo, hi = min(v + [0]), max(v + [0])
    y = lambda val: 200 - (val-lo)/(hi-lo or 1)*200
    def line(s, c):
        p = " ".join(f"{i*600/(len(d)-1):.1f},{y(s[x]):.1f}" for i, x in enumerate(d))
        return f'<polyline points="{p}" fill="none" stroke="{c}" stroke-width="1.8"/>'
    return (f'<h3>Rolling 1-year return: fund (teal) and benchmark (amber)</h3><svg viewBox="0 -5 600 210">'
            f'<line x1="0" x2="600" y1="{y(0)}" y2="{y(0)}" stroke="gray" stroke-dasharray="3"/>'
            f'{line(a,"#0f8b8d")}{line(b,"#d18b00")}</svg>'
            f'<small>{d[0]} to {d[-1]}. Range {pct(lo)} to {pct(hi)}</small>')

def holdings(code):
    rows = [r for r in csv.DictReader(open("holdings.csv")) if r["code"] == str(code)]
    months = sorted({r["month"] for r in rows})
    if not months: return "<p>Add monthly portfolio rows to holdings.csv to see sectors and top holdings.</p>"
    def agg(m, key):
        o = {}
        for r in rows:
            if r["month"] == m: o[r[key]] = o.get(r[key], 0) + float(r["weight"])
        return o
    out = ""
    for key, title, top in (("sector","Sectors",None), ("holding","Top 10 holdings",10)):
        now = agg(months[-1], key); old = agg(months[-2], key) if len(months) > 1 else None
        names = sorted(now, key=now.get, reverse=True)[:top]
        if old: names += [k for k in sorted(old, key=old.get, reverse=True)[:top] if k not in names]
        body = []
        for k in names:
            w = now.get(k, 0)
            ch = "n/a" if old is None else "New" if k not in old else "Exited" if k not in now else f"{w-old[k]:+.2f}"
            body.append([k, f"{w:.2f}%", ch])
        out += f"<h3>{title}, {E(months[-1])}</h3>" + table([key.title(), "Weight", "Change (pts)"], body)
        if key == "sector":
            risk = [[k, f"{w:.1f}%", "High concentration" if w >= 25 else "Watch" if w >= 15 else "Moderate",
                     CFG["sector_risks"].get(k, "Add a note in config.json")]
                    for k, w in sorted(now.items(), key=lambda x: -x[1]) if w >= 5]
            out += "<h3>Sector risks</h3>" + table(["Sector","Weight","Exposure","What could hurt"], risk)
    return out

def indices():
    rows = []
    for name, sym in CFG["indices"].items():
        try:
            j = get(f"https://query1.finance.yahoo.com/v8/finance/chart/{urllib.parse.quote(sym)}?range=10y&interval=1d")
            r = j["chart"]["result"][0]
            s = {date.fromtimestamp(t): c for t, c in zip(r["timestamp"], r["indicators"]["quote"][0]["close"]) if c}
            last = max(s)
            rows.append([name, f"{s[last]:,.0f}", str(last)] + [pct(rolling(s, n).get(last)) for _, n in WINDOWS])
        except Exception as ex:
            rows.append([name, "Unavailable", type(ex).__name__] + ["n/a"]*6)
    return table(["Index (price)","Close","Date"] + [w for w, _ in WINDOWS], rows)

def fund(c):
    name, f = nav(c["code"]); _, b = nav(c["benchmark_code"])
    last = max(f); rows = []
    for label, days in WINDOWS:
        rf_, rb = rolling(f, days), rolling(b, days)
        if not rf_: rows.append([label] + ["n/a"]*6); continue
        common = rf_.keys() & rb.keys(); vals = list(rf_.values())
        beat = f"{sum(rf_[x] > rb[x] for x in common)/len(common):.0%}" if common else "n/a"
        rows.append([label, pct(rf_.get(last)), pct(rb.get(max(b))), pct(st.mean(vals)), pct(min(vals)), pct(max(vals)), beat])
    mgr = [[c.get("manager",""), c.get("since",""), c.get("approach",""), c.get("track_record","")]]
    return (
            f"<section><h2>{E(name)}</h2><p>NAV ₹{f[last]:,.2f} on {last}. Benchmark: {E(c['benchmark'])}.</p>"
            "<h3>Returns (above 1 year: per year)</h3>"
            + table(["Period","Fund now","Benchmark now","Rolling average","Rolling low","Rolling high","Times fund beat benchmark"], rows)
            + chart(rolling(f, 365), rolling(b, 365))
            + f"<h3>Risk, last {CFG['ratio_years']} years</h3>"
            + table([k for k, _ in ratios(f, b)], [[v for _, v in ratios(f, b)]])
            + holdings(c["code"])
            + "<h3>Fund manager</h3>" + table(["Manager","Since","Approach","Track record"], mgr) + "</section>")

CSS = """:root{color-scheme:light}body{background:#fff;color:#17212b;font:15px/1.5 system-ui,sans-serif;max-width:1000px;margin:auto;padding:16px}
h2{border-top:3px solid #0f8b8d;padding-top:12px}.scroll{overflow-x:auto}table{border-collapse:collapse;width:100%}
td,th{padding:6px 10px;border-bottom:1px solid #8884;text-align:left;font-variant-numeric:tabular-nums}svg{width:100%}"""

def main():
    parts, ok = [], 0
    for c in CFG["funds"]:
        try: parts.append(fund(c)); ok += 1
        except Exception as ex: parts.append(f"<p>Fund {c['code']} failed: {E(ex)}</p>")
    if not ok: raise SystemExit("No fund loaded; keeping the previous page. " + "".join(parts))
    os.makedirs("docs", exist_ok=True)
    open("docs/index.html", "w", encoding="utf-8").write(
        f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><title>Fund dashboard</title>"
        f"<style>{CSS}</style><h1>Fund dashboard</h1><p>Built {date.today()}. Risk-free rate {pct(RF)}. Not investment advice. <a href=all.html>All funds</a></p>"
        f"<h2>Indices</h2>{indices()}{''.join(parts)}")

if __name__ == "__main__": main()
