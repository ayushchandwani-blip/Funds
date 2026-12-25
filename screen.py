"""All-funds screener: finds schemes in AMFI's daily list and writes docs/all.html."""
import csv, json, os, re, statistics as st, urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
import update as u
import sectors as sx

# name: (test on AMFI category, test on scheme name, pattern for the benchmark fund)
SECTOR = "sectoral|thematic|index|etf"
DEBT = r"\bbond|gilt|\bsdl\b|g-?sec|debt|liquid|overnight|money market|\bcrisil\b"

def fits(title, cat_re, name_re, cat, name):
    n = name.lower().replace("bank of india", "boi")  # a fund house name, not a sector
    if re.search(DEBT, n): return False
    if title.startswith("Nifty 50") and re.search(r"elss|tax|next ?50", n): return False
    return bool(re.search(cat_re, cat) and re.search(name_re, n))

CATS = {
 "Nifty 50 index funds and ETFs": ("index|etf", r"nifty ?50\b(?!.*(equal|value|quality|momentum|low vol|shariah|arbitrage))", r"uti nifty 50 index"),
 "Mid cap": (r"- mid ?cap fund", "", r"midcap 150 (index|etf)"),
 "Small cap": (r"- small ?cap fund", "", r"small ?cap 250 (index|etf)"),
 "Banking and finance": (SECTOR, r"bank(?!ing (and|&) psu)|financial|fin serv", r"nifty bank (index|etf)|bank bees"),
 "Healthcare": (SECTOR, r"health|pharma", r"(pharma|healthcare).*(index|etf|bees)"),
 "Defence": (SECTOR, r"defen[cs]e", r"defence.*(index|etf)"),
 "Infrastructure": (SECTOR, r"infra(?!.*debt)", r"infra.*(etf|index|bees)"),
 "Energy": (SECTOR, r"energy|power|natural resources", r"energy.*(etf|index)"),
 "Gold": ("gold|etf|fof|other", r"\bgold\b(?!.*(silver|mining))", r"gold (etf|bees)"),
 "Silver": ("silver|etf|fof|other", r"\bsilver\b(?!.*gold)", r"silver ?(etf|bees)"),
 "US equities": ("sectoral|thematic|index|etf|fof|overseas", r"\bu\.?s\.?\b|nasdaq|s&p ?500|america|fang", r"(s&p ?500|nasdaq ?100).*(index|etf)"),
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
        if etf or ("direct" in full and "growth" in full): out.append((int(p[0]), name, cat, next((x for x in p[1:3] if x.startswith("IN")), "")))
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
    try: return float(str(x).rstrip("%"))
    except ValueError: return None

def clamp(x): return max(0, min(100, x))
def mean(xs):
    xs = [x for x in xs if x is not None]
    return st.mean(xs) if xs else None

def info(isin):
    try: return u.get(f"https://mf.captnemo.in/kuvera/{isin}")[0]
    except Exception: return {}

BASE = "https://jagadeeshkmanne.github.io/capital-friends-india-mf-data/v1"
NON_EQUITY = {"Debt", "Money Market", "Cash", "REIT/InvIT", "Gold", "Silver", "Fund Units", "Other"}

def portfolio(code):
    """Latest monthly holdings from Capital Friends open data (CC BY 4.0)."""
    try:
        fund = u.get(f"{BASE}/latest/funds/{code}.json")
        sch = u.get(f"{BASE}/{fund['scheme']['path']}")
        rows = []
        for h in sch["holdings"]:
            asset = h.get("asset") or "Other"
            if asset == "Derivative": continue
            sector = (h.get("industry") or "Unclassified") if "Equity" in asset else asset
            rows.append({"month": sch["month"], "code": str(code), "holding": h["name"], "sector": sector, "weight": h["weight"]})
        meta = {"month": sch["month"], "source": sch.get("source", ""),
                "cap": sch.get("marketCap", {}), "assets": sch.get("assets", {})}
        return rows, meta
    except Exception:
        return [], {}

def record(code, name, cat, f, b, H, SPE, PE):
    if not f or max(f) < date.today() - timedelta(10): return None
    last = max(f); ret, bench, roll, beat = {}, {}, {}, {}
    ytd = [("YTD", (last - date(last.year, 1, 1)).days + 1)]
    for w, n in u.WINDOWS + ytd:
        r, rb = u.rolling(f, n), u.rolling(b, n) if b else {}
        ret[w] = round(r[last]*100, 2) if last in r else None
        bench[w] = round(rb[max(rb)]*100, 2) if rb else None
        if w in ("1Y", "3Y", "5Y") and r:
            roll[w] = round(st.mean(r.values())*100, 2)
            common = r.keys() & rb.keys()
            beat[w] = round(100*sum(r[x] > rb[x] for x in common)/len(common)) if common else None
    ratio = {}
    if b and len(f.keys() & b.keys()) > 200: ratio = {k: num(v) for k, v in u.ratios(f, b)}
    d = [x for x in sorted(f) if x >= last - timedelta(1095)]
    daily = [f[y]/f[x]-1 for x, y in zip(d, d[1:])]
    ratio["Std dev"] = round(st.stdev(daily)*252**.5*100, 2) if len(daily) > 200 else None
    rows = [r for r in H if r["code"].strip() == str(code)]
    months = sorted({r["month"] for r in rows})
    now = [r for r in rows if months and r["month"] == months[-1]]
    old = {r["holding"]: float(r["weight"]) for r in rows if len(months) > 1 and r["month"] == months[-2]}
    hold = [[r["holding"], r["sector"], float(r["weight"]), round(float(r["weight"])-old.get(r["holding"], 0), 2) if old else None] for r in now]
    sec = {}
    for r in now: sec[r["sector"]] = sec.get(r["sector"], 0) + float(r["weight"])
    sectors, prem, cover = [], 0, 0
    for k, w in sorted(sec.items(), key=lambda x: -x[1]):
        p, a = SPE.get(k.lower(), (None, None))
        gap = round((p/a-1)*100, 1) if p and a else None
        if gap is not None: prem += gap*w; cover += w
        sectors.append([k, round(w, 2), p, a, gap])
    eq = {k: w for k, w in sec.items() if k not in NON_EQUITY}
    total = sum(eq.values()) if sum(eq.values()) >= 50 else 0
    premium = prem/cover if total and cover >= .7*total else None
    ex = lambda w: ret[w]-bench[w] if ret.get(w) is not None and bench.get(w) is not None else None
    skill = mean([clamp(50+ex(w)*10) if ex(w) is not None else None for w in ("1Y", "3Y", "5Y")]
                 + list(beat.values()) + [clamp(50+ratio["Alpha (Jensen)"]*10) if ratio.get("Alpha (Jensen)") is not None else None])
    risk = mean([clamp(ratio[k]*m) if ratio.get(k) is not None else None for k, m in (("Sharpe", 66), ("Sortino", 45))]
                + [clamp(100-(ratio["Std dev"]-10)*5) if ratio.get("Std dev") is not None else None])
    parts = {"Sectors (25%)": (25, clamp(100-(max(eq.values())/total*100-25)*2) if total else None),
             "Valuation (25%)": (25, clamp(50-premium*2.5) if premium is not None else None),
             "Manager and past performance (25%)": (25, skill), "Risk (15%)": (15, risk),
             "Momentum, YTD (10%)": (10, clamp(50+ex("YTD")*5) if ex("YTD") is not None else None)}
    have = [(w, v) for w, v in parts.values() if v is not None]
    used = sum(w for w, _ in have)
    return {"code": code, "name": name, "cat": cat, "nav": f[last], "date": str(last), "first": str(min(f)),
            "ret": ret, "bench": bench, "roll": roll, "beat": beat, "ratio": ratio, "pe": PE.get(name.lower()),
            "premium": None if premium is None else round(premium, 1), "sectors": sectors, "holdings": sorted(hold, key=lambda x: -x[2]),
            "parts": {k: None if v is None else round(v) for k, (_, v) in parts.items()},
            "score": round(sum(w*v for w, v in have)/used) if used else None, "coverage": used}

PAGE = r"""<!doctype html><meta charset=utf-8><meta name=viewport content="width=device-width,initial-scale=1"><title>Fund dashboard</title>
<style>body{background:#fff;color:#17212b;font:14px system-ui,sans-serif;margin:0;padding:20px}h1{margin:0 0 4px}a{color:#0b57d0}
.s{overflow-x:auto;margin:10px 0 24px}table{border-collapse:collapse;width:100%}th,td{padding:7px 10px;border-bottom:1px solid #e3e7eb;text-align:left;white-space:nowrap}
th{background:#f4f6f8;cursor:pointer}input,select{padding:6px;border:1px solid #ccd3da;border-radius:6px}td input{width:6em}.g{background:#d9f2df}.y{background:#fff2bf}.r{background:#fbdada}
.k{display:inline-block;border:1px solid #e3e7eb;border-radius:8px;padding:10px 16px;margin:0 8px 8px 0}.k b{display:block;font-size:22px}tfoot{font-weight:600}body{font-size:12.5px;padding:12px}table{width:auto}th,td{padding:3px 6px;border:1px solid #e3e7eb;text-align:right;font-variant-numeric:tabular-nums}
th{white-space:normal;vertical-align:bottom;text-align:center}td:first-child{text-align:left;white-space:normal;min-width:190px;max-width:260px;position:sticky;left:0}
td:first-child:not([class]),td:first-child[class=""]{background:#fff}td input{width:3.6em;padding:2px 4px}td:first-child input{width:95%}
:root{color-scheme:dark}body,td:first-child:not([class]),td:first-child[class=""]{background:#000;color:#fff}a{color:#4dd2ff}
th{background:#1c1c1c;color:#fff}th,td{border-color:#333}input,select{background:#111;color:#fff;border-color:#555}.k{border-color:#333}
.g,.y,.r,.w{color:#000;font-weight:700}.g a,.y a,.r a{color:#000}.g{background:#00ff5a}.y{background:#ffee00}.r{background:#ff2020}.w{background:#fff}</style>
<div id=app>Loading</div><script>
let D,cat;const W=["1M","3M","6M","YTD","1Y","3Y","5Y"],R=["Sharpe","Sortino","Treynor","Alpha (Jensen)","Beta","Std dev","Tracking error","Information ratio"];
const esc=s=>String(s).replace(/[&<>"]/g,c=>"&#"+c.charCodeAt(0)+";"),f=v=>v==null||v===""?"n/a":v;
const band=(v,g,y)=>v==null?"":v>=g?"g":v>=y?"y":"r";
const vs=(a,b)=>a==null||b==null?"":a-b>2?"g":a-b>=-2?"y":"r";
const rc=(k,v)=>v==null?"":k=="Sharpe"?band(v,1,.5):k=="Sortino"?band(v,1.5,1):k=="Information ratio"?band(v,.5,0):k=="Alpha (Jensen)"?(v>2?"g":v>=-2?"y":"r"):k=="Tracking error"?(v<=4?"g":v<=8?"y":"r"):"";
const val=g=>g==null?["n/a",""]:g>5?["Overvalued","r"]:g<-5?["Undervalued","g"]:["Fair","w"];
const td=(v,c="")=>`<td class="${c}">${v}</td>`;
const table=(h,rows,foot="")=>`<div class=s><table><thead><tr>${h.map(x=>`<th>${x}</th>`).join("")}</tr></thead><tbody>${rows.join("")}</tbody><tfoot>${foot}</tfoot></table></div>`;
const SV="Sector valuation";
function pick(){return `<select id=c>${[...D.cats,SV].map(c=>`<option ${c==cat?"selected":""}>${c}</option>`).join("")}</select>`}
function sectors(){const S=D.sectorpe||[];
const cmp=(now,h)=>{if(h==null)return td("n/a");const g=(now/h-1)*100;return td(`${h} (${g>0?"+":""}${g.toFixed(0)}%)`,val(g)[1])};
const rows=S.map(x=>{const[t,k]=val(x.med[0]==null?null:(x.now/x.med[0]-1)*100);return"<tr>"+td(x.name)+td(x.now)+[...x.avg,...x.med].map(h=>cmp(x.now,h)).join("")+td(t,k)+"</tr>"});
app.innerHTML=`<h1>Fund dashboard</h1>${pick()}<p>NSE index P/E as of ${S.length?S[0].date:"n/a"}, weekly history. In brackets: today’s P/E against that figure. Red: more than 5% above. White: within 5%. Green: more than 5% below. View uses the 5 year median. NSE changed its earnings basis in April 2021, so 10 year figures are not fully like for like.</p>`+(S.length?table(["Sector","P/E now","1Y average","3Y average","5Y average","10Y average","5Y median","10Y median","View"],rows):"<p>NSE data could not be loaded on the last run.</p>");
c.onchange=()=>{cat=c.value;list()}}
function list(){if(cat==SV)return sectors();const L=D.funds.filter(x=>x.cat==cat),H=["Fund","Score",...W,...R,"P/E"];
const cells=x=>[x.score,...W.map(w=>x.ret[w]),...R.map(k=>x.ratio[k]),x.pe];
const rows=L.map(x=>"<tr>"+td(`<a href="#${x.code}">${esc(x.name.replace(/[-( ]*(direct|growth)( plan| option)?\)?/gi," ").trim())}</a>`)+cells(x).map((v,i)=>td(f(v)+(i==0&&v!=null&&x.coverage<100?"*":""),i==0?band(v,70,50):i>0&&i<8?vs(v,x.bench[W[i-1]]):i>=8&&i<16?rc(R[i-8],v):"")).join("")+"</tr>");
const stat=(n,fn)=>"<tr>"+td(n)+H.slice(1).map((_,i)=>{const a=L.map(x=>cells(x)[i]).filter(v=>v!=null&&v!=="").map(Number).filter(v=>!isNaN(v)).sort((p,q)=>p-q);return td(a.length?fn(a).toFixed(2):"n/a")}).join("")+"</tr>";
const foot=stat("Category average",a=>a.reduce((p,q)=>p+q)/a.length)+stat("Category median",a=>(a[(a.length-1)>>1]+a[a.length>>1])/2);
const t=table(H,rows,foot).replace("</tr></thead>","</tr><tr>"+H.map(()=>'<td><input placeholder="filter"></td>').join("")+"</tr></thead>");
app.innerHTML=`<h1>Fund dashboard</h1><p>Built ${D.built}. Returns in %, above 1 year per year. Returns vs benchmark: green above +2, yellow within 2, red below −2. Filter with text, &gt;10 or &lt;0.5. * Score is partial: some inputs, such as P/E, are missing. Not investment advice.</p>${pick()} Benchmark: ${esc(D.bench[cat])}${t}`;
c.onchange=()=>{cat=c.value;list()}}
function fund(x){const i=x.info,K=(n,v,c="")=>`<span class="k ${c}">${n}<b>${f(v)}</b></span>`;
app.innerHTML=`<a href="#">Back to all funds</a><h1>${esc(x.name)}</h1><p>${x.cat}. Scheme code ${x.code}. Benchmark: ${esc(D.bench[x.cat])}</p>`
+K(x.coverage<100?"Score*":"Score",x.score,band(x.score,70,50))+K("NAV "+x.date,x.nav)+K("Fund manager",esc(f(i.fund_manager)))+K("Inception",i.start_date||"NAV from "+x.first)+K("Expense ratio %",esc(f(i.expense_ratio)))+K("Fund P/E",x.pe)
+(x.port&&x.port.month?`<p>Portfolio as of ${esc(x.port.month)}. Data: <a href="https://capitalfriends.in">Capital Friends</a> (CC BY 4.0). <a href="${esc(x.port.source)}">Fund house file</a></p>`+[["Market cap",x.port.cap],["Asset mix",x.port.assets]].map(([n,o])=>`<h3>${n} %</h3><p>`+Object.entries(o).filter(e=>e[1]).map(([k,v])=>`<span class=k>${esc(k)}<b>${v}</b></span>`).join("")+"</p>").join(""):"")
+"<h2>Score breakdown</h2>"+table(["Part","Out of 100"],Object.entries(x.parts).map(([k,v])=>"<tr>"+td(k)+td(f(v),band(v,70,50))+"</tr>"))
+"<h2>Returns and momentum</h2>"+table(["Period","Fund %","Benchmark %","Rolling average %","Times beat benchmark %"],W.map(w=>"<tr>"+td(w)+td(f(x.ret[w]),vs(x.ret[w],x.bench[w]))+td(f(x.bench[w]))+td(f(x.roll[w]))+td(f(x.beat[w]))+"</tr>"))
+"<h2>Risk</h2>"+table(["Measure","Value"],R.map(k=>"<tr>"+td(k)+td(f(x.ratio[k]),rc(k,x.ratio[k]))+"</tr>"))
+"<h2>Sectors and valuation</h2>"+(x.sectors.length?table(["Sector","Weight %","P/E now","5 year average P/E","Gap %","View"],x.sectors.map(s=>{const[t,c]=val(s[4]);return"<tr>"+[s[0]&&esc(s[0]),s[1],f(s[2]),f(s[3]),f(s[4])].map(v=>td(v)).join("")+td(t,c)+"</tr>"})):"<p>No portfolio found for this fund in the holdings data.</p>")
+"<h2>Holdings</h2>"+(x.holdings.length?table(["Holding","Sector","Weight %","Change"],x.holdings.map(h=>"<tr>"+[esc(h[0]),esc(h[1]),h[2],f(h[3])].map(v=>td(v)).join("")+"</tr>")):"<p>No portfolio found for this fund in the holdings data.</p>");scrollTo(0,0)}
function route(){const x=D.funds.find(x=>"#"+x.code==location.hash);x?fund(x):list()}
addEventListener("hashchange",route);
addEventListener("click",e=>{const h=e.target.closest("th");if(!h)return;const t=h.closest("table"),i=h.cellIndex,d=h.d=-(h.d||1),v=r=>{const s=r.cells[i].textContent,n=parseFloat(s);return s=="n/a"?-d*1e9:isNaN(n)?s:n};[...t.tBodies[0].rows].sort((a,b)=>(v(a)>v(b)?1:v(a)<v(b)?-1:0)*d).forEach(r=>t.tBodies[0].append(r))});
addEventListener("input",e=>{if(e.target.tagName!="INPUT")return;const t=e.target.closest("table"),q=[...t.querySelectorAll("input")].map(x=>x.value.trim().toLowerCase());for(const r of t.tBodies[0].rows)r.hidden=!q.every((s,i)=>{const c=r.cells[i].textContent.toLowerCase(),m=s.match(/^([<>]) *(-?[\d.]+)$/);return m?(m[1]==">"?parseFloat(c)>+m[2]:parseFloat(c)<+m[2]):c.includes(s)})});
fetch("data.json",{cache:"no-store"}).then(r=>r.json()).then(j=>{D=j;cat=D.cats[0];route()})</script>"""

def main():
    schemes = scheme_list()
    PE = {r["fund"].strip().lower(): r["pe"].strip() for r in read_csv("pe.csv")}
    SPE = {r["sector"].strip().lower(): (num(r.get("pe")), num(r.get("avg5"))) for r in read_csv("sector_pe.csv")}
    H = read_csv("holdings.csv"); funds, benches = [], {}
    SEC = sx.build(); SPE = sx.Lookup(SPE, SEC)
    for title, (cat_re, name_re, bench_re) in CATS.items():
        picks = [(c, n, i) for c, n, k, i in schemes if fits(title, cat_re, name_re, k, n)]
        cands = [(c, n) for c, n, _, _ in schemes if re.search(bench_re, n.lower())][:8]
        with ThreadPoolExecutor(8) as ex:
            list(ex.map(history, [p[0] for p in picks] + [c for c, _ in cands]))
            infos = list(ex.map(info, [p[2] for p in picks]))
            ports = list(ex.map(portfolio, [p[0] for p in picks]))
        bc, benches[title] = max(cands, key=lambda x: len(history(x[0])), default=(None, "none found"))
        b = history(bc) if bc else {}
        for (c, n, _), extra, (auto, meta) in zip(picks, infos, ports):
            manual = [x for x in H if x["code"].strip() == str(c)]
            r = record(c, n, title, history(c), b, manual or auto, SPE, PE)
            if r: r["port"] = {} if manual else meta
            if r: r["info"] = {k: extra.get(k) for k in ("fund_manager", "start_date", "expense_ratio")}; funds.append(r)
        print(title, sum(x["cat"] == title for x in funds), "| benchmark:", benches[title])
    if not funds: raise SystemExit("No funds loaded; keeping the previous page.")
    os.makedirs("docs", exist_ok=True)
    json.dump({"built": str(date.today()), "cats": list(CATS), "bench": benches, "funds": funds, "sectorpe": SEC}, open("docs/data.json", "w"))
    for page in ("index.html", "all.html"): open(f"docs/{page}", "w", encoding="utf-8").write(PAGE)

if __name__ == "__main__": main()
