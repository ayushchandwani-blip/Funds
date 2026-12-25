"""All-funds screener: finds schemes in AMFI's daily list and writes docs/all.html."""
import csv, os, re, statistics as st, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import update as u

# name: (test on AMFI category, test on scheme name, pattern for the benchmark fund)
CATS = {
 "Nifty 50 index funds and ETFs": ("", r"nifty ?50\b(?!.*(equal|value|quality|momentum|low vol|shariah|arbitrage))", r"uti nifty 50 index"),
 "Mid cap": (r"- mid ?cap fund", "", r"midcap 150 (index|etf)"),
 "Small cap": (r"- small ?cap fund", "", r"small ?cap 250 (index|etf)"),
 "Banking and finance": ("equity|index|etf", r"bank(?!ing (and|&) psu)|financial|fin serv", r"nifty bank (index|etf)|bank bees"),
 "Healthcare": ("equity|index|etf", r"health|pharma", r"(pharma|healthcare).*(index|etf|bees)"),
 "Defence": ("equity|index|etf", r"defen[cs]e", r"defence.*(index|etf)"),
 "Infrastructure": ("equity|index|etf", r"infra(?!.*debt)", r"infra.*(etf|index|bees)"),
 "Energy": ("equity|index|etf", r"energy|power|natural resources", r"energy.*(etf|index)"),
 "Gold": ("gold|etf|fof|other", r"\bgold\b(?!.*(silver|mining))", r"gold (etf|bees)"),
 "Silver": ("silver|etf|fof|other", r"\bsilver\b(?!.*gold)", r"silver ?(etf|bees)"),
 "US equities": ("equity|index|etf|fof", r"\bu\.?s\.?\b|nasdaq|s&p ?500|america|fang", r"(s&p ?500|nasdaq ?100).*(index|etf)"),
}

def scheme_list():
    req = urllib.request.Request("https://portal.amfiindia.com/spages/NAVAll.txt", headers={"User-Agent": "Mozilla/5.0"})
    cat, out = "", []
    for line in urllib.request.urlopen(req, timeout=120).read().decode("utf-8", "replace").splitlines():
        if "Schemes" in line and ";" not in line: cat = line.lower(); continue
        p = [x.strip() for x in line.split(";")]
        if len(p) < 6 or not p[0].isdigit(): continue
        name = max((x for x in p[1:] if not re.fullmatch(r"IN[A-Z0-9]{10}", x)), key=len)
        full = " ".join(p[1:]).lower()
        etf = "etf" in full or "bees" in full
        if re.search(r"idcw|dividend|bonus|segregated", full): continue
        if etf or ("direct" in full and "growth" in full): out.append((int(p[0]), name, cat))
    return out

CACHE = {}
def history(code):
    if code not in CACHE:
        try:
            s = u.nav(code)[1]; d = sorted(s)
            # a jump above 25% in a day is treated as a unit split: keep only what follows
            cut = max((b for a, b in zip(d, d[1:]) if abs(s[b]/s[a]-1) > .25), default=d[0])
            CACHE[code] = {k: v for k, v in s.items() if k >= cut}
        except Exception: CACHE[code] = {}
    return CACHE[code]

def row(name, f, b):
    if not f or max(f) < date.today() - timedelta(10): return None
    rolls = {w: u.rolling(f, n) for w, n in u.WINDOWS}
    out = [name] + [u.pct(rolls[w].get(max(f))) for w, _ in u.WINDOWS]
    for w, n in (("1Y", 365), ("3Y", 1095)):
        r, rb = rolls[w], u.rolling(b, n) if b else {}
        common = r.keys() & rb.keys()
        out += [u.pct(st.mean(r.values()) if r else None),
                f"{sum(r[x] > rb[x] for x in common)/len(common):.0%}" if common else "n/a"]
    both = sorted(f.keys() & b.keys()) if b else []
    if len(both) > 200:
        out += [v for _, v in u.ratios(f, b)]
        span = min((both[-1]-both[0]).days/365, u.CFG["ratio_years"])
        out.append(f"{span:.1f}")
    else: out += ["n/a"] * 8
    return out

def read_csv(path):
    return list(csv.DictReader(open(path, encoding="utf-8-sig"))) if os.path.exists(path) else []

def num(x):
    try: return float(x.rstrip("%"))
    except ValueError: return None

def grid(head, rows):
    cells = lambda r: "".join(f"<td>{u.E(c)}</td>" for c in r)
    foot = ""
    for label, fn in (("Category average", st.mean), ("Category median", st.median)):
        out = [label]
        for i in range(1, len(head)):
            col = [r[i] for r in rows if num(r[i]) is not None]
            suffix = "%" if col and col[0].endswith("%") else ""
            out.append(f"{fn(map(num, col)):.2f}{suffix}" if col and head[i] != "Years used" else "")
            if head[i] == "P/E" and col: out[-1] += f" ({len(col)} funds)"
        foot += f"<tr>{cells(out)}</tr>"
    return ("<div class=scroll><table><thead><tr>" + "".join(f"<th>{u.E(h)}</th>" for h in head) + "</tr><tr>"
            + "".join(f"<td><input aria-label='Filter {u.E(h)}' placeholder='filter'></td>" for h in head)
            + "</tr></thead><tbody>" + "".join(f"<tr>{cells(r)}</tr>" for r in rows)
            + f"</tbody><tfoot>{foot}</tfoot></table></div>")

HEAD = ["Fund"] + [w for w, _ in u.WINDOWS] + ["Rolling 1Y avg", "1Y beat", "Rolling 3Y avg", "3Y beat",
    "Sharpe", "Sortino", "Treynor", "Alpha", "Beta", "Tracking error", "Info ratio", "Years used", "P/E"]
JS = """<script>
document.addEventListener('click',e=>{const th=e.target.closest('th');if(!th)return;const t=th.closest('table');if(!t.tFoot)return;
const i=th.cellIndex,d=th.d=-(th.d||1),v=r=>{const s=r.cells[i].textContent,n=parseFloat(s);return s==='n/a'||s===''?-d*1e9:isNaN(n)?s:n};
[...t.tBodies[0].rows].sort((a,b)=>{const x=v(a),y=v(b);return (x>y?1:x<y?-1:0)*d}).forEach(r=>t.tBodies[0].append(r))});
document.addEventListener('input',e=>{const t=e.target.closest('table');if(!t)return;const f=[...t.querySelectorAll('input')].map(x=>x.value.trim().toLowerCase());
for(const r of t.tBodies[0].rows)r.hidden=!f.every((q,i)=>{if(!q)return true;const s=r.cells[i].textContent.toLowerCase(),m=q.match(/^([<>]=?) *(-?[0-9.]*)$/);
if(!m)return s.includes(q);if(!m[2])return true;const n=parseFloat(s),k=+m[2];return !isNaN(n)&&{'>':n>k,'<':n<k,'>=':n>=k,'<=':n<=k}[m[1]]})})</script>"""

def main():
    schemes = scheme_list(); body = ""
    pe = {r["fund"].strip().lower(): r["pe"].strip() for r in read_csv("pe.csv")}
    sectors = read_csv("sector_pe.csv")
    if sectors: body += "<h2>Sector P/E</h2>" + u.table(["Sector", "P/E", "As of"], [[r["sector"], r["pe"], r["as_of"]] for r in sectors])
    for title, (cat_re, name_re, bench_re) in CATS.items():
        picks = [(c, n) for c, n, k in schemes if re.search(cat_re, k) and re.search(name_re, n.lower())]
        cands = [(c, n) for c, n, _ in schemes if re.search(bench_re, n.lower())][:8]
        with ThreadPoolExecutor(8) as ex: list(ex.map(history, [c for c, _ in picks + cands]))
        bc, bn = max(cands, key=lambda x: len(history(x[0])), default=(None, "none found"))
        b = history(bc) if bc else {}
        rows = [r for c, n in picks if (r := row(n, history(c), b))]
        rows = [r + [pe.get(r[0].strip().lower()) or "n/a"] for r in rows]
        body += (f"<h2>{u.E(title)} ({len(rows)})</h2><p>Benchmark: {u.E(bn)}. "
                 f"{len(picks)-len(rows)} skipped (no current data).</p>" + grid(HEAD, rows))
        print(title, len(rows), "| benchmark:", bn)
    os.makedirs("docs", exist_ok=True)
    open("docs/all.html", "w", encoding="utf-8").write(
        f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'><title>All funds</title>"
        f"<style>{u.CSS} body{{max-width:none}} th{{cursor:pointer}} td,th{{white-space:nowrap}} input{{width:7em}} tfoot{{font-weight:600}}</style>"
        f"<h1>All funds</h1><p><a href=index.html>Focus funds</a>. Built {date.today()}. Tap a column name to sort. Type in a box to filter: text, or >15, <0.5.</p>{body}{JS}")

if __name__ == "__main__": main()
