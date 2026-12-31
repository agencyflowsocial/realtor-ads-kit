#!/usr/bin/env python3
"""Reads a Meta Ads Manager export (CSV or XLSX) and says which ads can be judged.
usage: python read_export.py FILE [--target COST_PER_LEAD]

How ads are judged: work out how many leads each ad should have for the money it spent, then ask how likely its real number is by luck alone.
Unlikely and low = STOP. Unlikely and high = KEEP. Not enough spend to tell = TOO EARLY. Otherwise = OKAY."""
import argparse, csv, io, math, re, sys

LUCK = 0.10        # call it when luck alone would do this less than 1 time in 10
MIN_EXPECTED = 3   # an ad needs enough spend for about 3 leads before it can be judged

def fail(msg): print(f"Problem: {msg}"); sys.exit(1)

def number(v):
    if v is None: return 0.0
    if isinstance(v, (int, float)): return 0.0 if isinstance(v, float) and math.isnan(v) else float(v)
    s = re.sub(r"[^\d,.\-]", "", str(v))
    if not re.search(r"\d", s): return 0.0
    if "," in s and "." in s:
        s = s.replace(",", "") if s.rfind(".") > s.rfind(",") else s.replace(".", "").replace(",", ".")
    elif "," in s:
        s = s.replace(",", "") if re.fullmatch(r"-?\d{1,3}(,\d{3})+", s) else s.replace(",", ".")
    try: return float(s)
    except ValueError: return 0.0

def rows_of(path):
    if path.lower().endswith((".xlsx", ".xlsm")):
        try: import openpyxl
        except ImportError: fail("this Excel file can't be opened here. Export it as CSV instead.")
        return [list(r) for r in openpyxl.load_workbook(path, data_only=True).worksheets[0].iter_rows(values_only=True)]
    try: raw = open(path, "rb").read()
    except OSError: fail(f"can't open {path}")
    if raw[:4] == b"PK\x03\x04" or raw[:4] == b"\xd0\xcf\x11\xe0": fail("this is an Excel file with the wrong ending or an old .xls. Export it as CSV or .xlsx.")
    for enc in (["utf-16"] if raw[:2] in (b"\xff\xfe", b"\xfe\xff") else ["utf-8-sig", "cp1252", "latin-1"]):
        try: text = raw.decode(enc); break
        except UnicodeDecodeError: continue
    else: fail("can't read the text in this file. Export it as CSV again.")
    sep = max(",;\t", key=lambda d: max((l.count(d) for l in text.splitlines()[:10]), default=0))
    return list(csv.reader(io.StringIO(text), delimiter=sep))

def load(path):
    rows = rows_of(path)
    clean = lambda c: re.sub(r"\s+", " ", str(c or "")).strip().lower()
    at = next((i for i, r in enumerate(rows[:15]) if any(clean(c).startswith("amount spent") for c in r)), None)
    if at is None: fail("no 'Amount spent' column. In Ads Manager, export the Ads tab with ad name, amount spent and results.")
    head = [clean(c) for c in rows[at]]
    def col(*names, starts=False):
        return next((i for n in names for i, h in enumerate(head) if (h.startswith(n) if starts else h == n)), None)
    c = {"campaign": col("campaign name"), "adset": col("ad set name"), "ad": col("ad name"), "spend": col("amount spent", starts=True),
         "leads": col("leads", "leads (form)", "on-facebook leads", "meta leads"), "results": col("results", "result"),
         "kind": col("result indicator", "result type", "results type"), "impr": col("impressions"), "clicks": col("link clicks"),
         "from": col("reporting starts"), "to": col("reporting ends")}
    level = next((k for k in ("ad", "adset", "campaign") if c[k] is not None), None)
    if not level: fail("no ad, ad set or campaign name column.")
    if c["leads"] is None and c["results"] is None: fail("no 'Results' or 'Leads' column.")
    m = re.search(r"\(([a-z]{3})\)", head[c["spend"]])
    info = {"level": level, "currency": m.group(1).upper() if m else "", "warnings": [], "other": {}, "dates": set()}
    get = lambda r, k: r[c[k]] if c[k] is not None and c[k] < len(r) else None
    body = [r for r in rows[at + 1:] if str(get(r, level) or "").strip()]        # Meta's total row has no name
    use_leads = c["leads"] is not None and any(number(get(r, "leads")) for r in body)
    if not use_leads and c["kind"] is None: info["warnings"].append("The file doesn't say what 'Results' counts. Confirm they are leads, not clicks or views.")
    kinds = {}
    for r in body:
        k = str(get(r, "kind") or "").strip().lower()
        if k: kinds.setdefault(tuple(str(get(r, x) or "") for x in ("campaign", "adset", "ad")), k)
    ads = {}
    for r in body:
        key = tuple(str(get(r, x) or "") for x in ("campaign", "adset", "ad")); kind = kinds.get(key, "")
        spend = number(get(r, "spend"))
        if not use_leads and kind and "lead" not in kind: info["other"][kind] = info["other"].get(kind, 0) + spend; continue
        a = ads.setdefault(key, {"name": str(get(r, level)).strip(), "adset": key[1], "spend": 0, "leads": 0, "impr": 0, "clicks": 0})
        a["spend"] += spend; a["leads"] += number(get(r, "leads" if use_leads else "results"))
        a["impr"] += number(get(r, "impr")); a["clicks"] += number(get(r, "clicks"))
        for d in ("from", "to"):
            if get(r, d): info["dates"].add(str(get(r, d))[:10])
    ads = [a for a in ads.values() if a["spend"] > 0 or a["leads"] > 0]
    names = [a["name"] for a in ads]
    for a in ads:
        if names.count(a["name"]) > 1 and level == "ad" and a["adset"]: a["name"] += f" [{a['adset']}]"
    return ads, info

def poisson_low(k, mean): return sum(math.exp(-mean + i * math.log(mean) - math.lgamma(i + 1)) for i in range(int(k) + 1)) if mean > 0 else 1.0
def binom_low(k, n, p):
    if p >= 1: return 1.0 if k >= n else 0.0
    return sum(math.exp(math.lgamma(n + 1) - math.lgamma(i + 1) - math.lgamma(n - i + 1) + i * math.log(p) + (n - i) * math.log(1 - p)) for i in range(int(k) + 1))

def judge(ads, target=None):
    spend, leads = sum(a["spend"] for a in ads), round(sum(a["leads"] for a in ads))
    for a in ads:
        k = round(a["leads"])
        if target: exp = a["spend"] / target; low = lambda x: poisson_low(x, exp)
        elif len(ads) > 1 and leads and a["spend"] > 0: share = a["spend"] / spend; exp = leads * share; low = lambda x: binom_low(x, leads, share)
        else: a["expected"], a["verdict"] = None, "TOO EARLY"; continue
        a["expected"] = exp
        fewer = low(k); more = 1 - (low(k - 1) if k > 0 else 0)
        # a clear winner can show on little spend, but still needs a few leads behind it
        a["verdict"] = ("KEEP" if k >= MIN_EXPECTED and more < LUCK else "STOP" if exp >= MIN_EXPECTED * 0.75 and fewer < LUCK
                        else "TOO EARLY" if exp < MIN_EXPECTED else "OKAY")
    return spend, leads

def main():
    p = argparse.ArgumentParser(); p.add_argument("file"); p.add_argument("--target", type=float); o = p.parse_args()
    if o.target is not None and o.target <= 0: fail("--target must be more than 0")
    ads, info = load(o.file)
    for k, s in info["other"].items(): info["warnings"].append(f"Left out {s:,.2f} of spend because its results are '{k}', not leads.")
    if not ads: [print("Warning:", w) for w in info["warnings"]]; fail("no ads with spend and lead results in this file.")
    spend, leads = judge(ads, o.target); cur = info["currency"]; base = o.target or (spend / leads if leads else None)
    d = sorted(info["dates"]); print(f"Level: {info['level']}   Dates: {d[0] + ' to ' + d[-1] if d else 'not in file'}   Currency: {cur or 'not in file'}")
    print(f"Total: {spend:,.2f} spent, {leads} leads, {f'{spend / leads:,.2f} per lead' if leads else 'no leads'}")
    print(f"Compared with: {'their target of ' + format(o.target, ',.2f') if o.target else 'the average of all ads in this file'}\n")
    for w in info["warnings"]: print("Warning:", w)
    print(f"{'VERDICT':<10} {'SPENT':>10} {'LEADS':>6} {'PER LEAD':>9} {'LINK CTR':>8}  AD")
    order = {"KEEP": 0, "OKAY": 1, "TOO EARLY": 2, "STOP": 3}
    for a in sorted(ads, key=lambda a: (order[a["verdict"]], -a["spend"])):
        cpl = f"{a['spend'] / a['leads']:,.2f}" if a["leads"] else "-"; ctr = f"{100 * a['clicks'] / a['impr']:.2f}%" if a["impr"] and a["clicks"] else "-"
        print(f"{a['verdict']:<10} {a['spend']:>10,.2f} {round(a['leads']):>6} {cpl:>9} {ctr:>8}  {a['name']}")
    if len(ads) == 1 and not o.target: print("\nOnly one ad, so there's nothing to compare it with. Ask what cost per lead works for them and run again with --target.")
    elif not leads and not o.target: print("\nNo leads yet, so ads can't be compared. Ask what cost per lead works for them and run again with --target. Also check the lead form works.")
    elif base: 
        early = [a for a in ads if a["verdict"] == "TOO EARLY"]
        if early: print(f"\nTOO EARLY ads need about {MIN_EXPECTED * base:,.0f} {cur} of spend each, in total, before they can be judged.")

if __name__ == "__main__": main()
