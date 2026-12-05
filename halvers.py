#!/usr/bin/env python3
"""
Daily list of UK & Irish horses that traded at half their Betfair SP (or lower)
in-running in at least 40% of their runs over the last 12 months (min 8 runs).

Data: Betfair's free BSP files, https://promo.betfair.com/betfairsp/prices/
  e.g. dwbfpricesukwin05122026.csv / dwbfpricesirewin05122026.csv
Needs only Python 3.8+ and an internet connection (standard library only).

Usage:
  python halvers.py                      # download/update files, build the list
  python halvers.py --runners today.txt  # also flag horses running today
                                         # (one horse name per line)
  python halvers.py --no-download        # use files already in ./bsp_data

"Halved" = in-play low (IPMIN) <= BSP / 2, the same definition doubleorbust.com
uses. Only runners with BSP >= --min-bsp (default 2.02) are counted.
"""
import argparse
import csv
import html
import os
import re
import sys
import time
import urllib.error
import urllib.request
from collections import defaultdict
from datetime import datetime, timedelta

BASE = "https://promo.betfair.com/betfairsp/prices/"
REGIONS = ("uk", "ire")


def file_url(region, d):
    return f"{BASE}dwbfprices{region}win{d:%d%m%Y}.csv"


def download(data_dir, days):
    """Fetch any missing daily files. Past files are cached, so after the first
    run only the newest few days are fetched."""
    os.makedirs(data_dir, exist_ok=True)
    stats = {"ok": 0, "404": 0, "other_http": 0, "errors": 0, "first_problem": ""}
    today = datetime.now().date()
    for i in range(days + 1):
        d = today - timedelta(days=i)
        for region in REGIONS:
            path = os.path.join(data_dir, os.path.basename(file_url(region, d)))
            recent = i <= 2  # always refresh the latest days (files can update)
            if os.path.exists(path) and not recent:
                continue
            try:
                req = urllib.request.Request(file_url(region, d), headers={"User-Agent": "Mozilla/5.0"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    data = r.read()
                with open(path, "wb") as f:
                    f.write(data)
                stats["ok"] += 1
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    stats["404"] += 1
                else:
                    stats["other_http"] += 1
                    stats["first_problem"] = stats["first_problem"] or f"HTTP {e.code} for {file_url(region, d)}"
            except Exception as e:  # network hiccup: carry on
                stats["errors"] += 1
                stats["first_problem"] = stats["first_problem"] or f"{e} for {file_url(region, d)}"
            time.sleep(0.15)  # be polite
    return stats


def to_float(x):
    try:
        return float(x)
    except (TypeError, ValueError):
        return None


def parse_dt(s):
    for fmt in ("%d-%m-%Y %H:%M", "%d/%m/%Y %H:%M", "%Y-%m-%d %H:%M:%S", "%d-%m-%Y %H:%M:%S"):
        try:
            return datetime.strptime(s.strip(), fmt)
        except (ValueError, AttributeError):
            pass
    return None


def clean_name(n):
    n = re.sub(r"^\s*\d+\.\s*", "", n or "")  # drop cloth number if present
    return re.sub(r"\s+", " ", n).strip()


def key(n):
    return re.sub(r"[^a-z0-9]", "", clean_name(n).lower())


def load_runs(data_dir, since, min_bsp, diag):
    seen = set()
    runs = []
    diag.update({"files_read": 0, "rows": 0, "bad_date": 0, "too_old": 0,
                 "no_bsp": 0, "no_inplay_low": 0, "bsp_below_min": 0,
                 "header": "", "sample_row": ""})
    for fn in sorted(os.listdir(data_dir)):
        if not fn.endswith(".csv"):
            continue
        diag["files_read"] += 1
        with open(os.path.join(data_dir, fn), newline="", encoding="utf-8-sig") as f:
            for row in csv.DictReader(f):
                row = {(k or "").strip().upper(): v for k, v in row.items()}
                diag["rows"] += 1
                if not diag["header"]:
                    diag["header"] = ", ".join(row.keys())
                    diag["sample_row"] = str(dict(list(row.items())[:16]))
                dt = parse_dt(row.get("EVENT_DT", ""))
                bsp, ipmin = to_float(row.get("BSP")), to_float(row.get("IPMIN"))
                if not dt:
                    diag["bad_date"] += 1
                    continue
                if dt < since:
                    diag["too_old"] += 1
                    continue
                if not bsp:
                    diag["no_bsp"] += 1
                    continue
                if not ipmin:
                    diag["no_inplay_low"] += 1
                    continue
                if bsp < min_bsp:
                    diag["bsp_below_min"] += 1
                    continue
                name = clean_name(row.get("SELECTION_NAME"))
                uid = (row.get("EVENT_ID"), name)
                if uid in seen:  # files overlap / get re-downloaded
                    continue
                seen.add(uid)
                runs.append({
                    "key": key(name), "name": name, "dt": dt,
                    "race": f"{row.get('MENU_HINT', '').strip()} {row.get('EVENT_NAME', '').strip()}".strip(),
                    "bsp": bsp, "ipmin": ipmin,
                    "won": str(row.get("WIN_LOSE", "")).strip() in ("1", "1.0"),
                })
    return runs


def build(runs, min_runs, min_rate):
    by = defaultdict(list)
    for r in runs:
        by[r["key"]].append(r)
    out = []
    for k, rs in by.items():
        n = len(rs)
        halved = [r for r in rs if r["ipmin"] <= r["bsp"] / 2]
        if n < min_runs or len(halved) / n < min_rate:
            continue
        hw = sum(r["won"] for r in halved)
        last = max(rs, key=lambda r: r["dt"])
        out.append({
            "key": k, "horse": last["name"], "runs": n, "halved": len(halved),
            "halve_rate_pct": round(100 * len(halved) / n, 1),
            "halved_and_won": hw,
            "halved_and_lost": len(halved) - hw,
            "wins_total": sum(r["won"] for r in rs),
            "avg_bsp": round(sum(r["bsp"] for r in rs) / n, 2),
            "avg_inplay_low_pct_of_bsp": round(100 * sum(r["ipmin"] / r["bsp"] for r in rs) / n, 1),
            "last_run": last["dt"].strftime("%Y-%m-%d"),
            "last_race": last["race"],
        })
    out.sort(key=lambda x: (-x["halve_rate_pct"], -x["runs"]))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=365)
    ap.add_argument("--min-runs", type=int, default=8)
    ap.add_argument("--min-rate", type=float, default=0.40)
    ap.add_argument("--min-bsp", type=float, default=2.02)
    ap.add_argument("--data-dir", default="bsp_data")
    ap.add_argument("--out-dir", default="output")
    ap.add_argument("--runners", help="text file of today's runners, one name per line")
    ap.add_argument("--no-download", action="store_true")
    a = ap.parse_args()

    diag = {}
    if not a.no_download:
        diag["download"] = download(a.data_dir, a.days)
    since = datetime.now() - timedelta(days=a.days)
    runs = load_runs(a.data_dir, since, a.min_bsp, diag)
    diag["runs_counted"] = len(runs)
    rows = build(runs, a.min_runs, a.min_rate)
    diag["horses_matching"] = len(rows)
    diag_text = "\n".join(f"{k}: {v}" for k, v in diag.items())
    print(diag_text)

    todays = set()
    if a.runners:
        with open(a.runners, encoding="utf-8") as f:
            todays = {key(l) for l in f if l.strip()}
    for r in rows:
        r["running_today"] = "YES" if r["key"] in todays else ""
    if todays:  # runners first
        rows.sort(key=lambda r: r["running_today"] != "YES")

    os.makedirs(a.out_dir, exist_ok=True)
    stamp = datetime.now().strftime("%Y-%m-%d")
    cols = ["horse", "running_today", "runs", "halved", "halve_rate_pct", "halved_and_won",
            "halved_and_lost", "wins_total", "avg_bsp", "avg_inplay_low_pct_of_bsp",
            "last_run", "last_race"]
    with open(os.path.join(a.out_dir, f"halvers_{stamp}.csv"), "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=cols, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)

    head = "".join(f"<th>{c.replace('_', ' ')}</th>" for c in cols)
    body = "".join(
        "<tr>" + "".join(f"<td>{html.escape(str(r.get(c, '')))}</td>" for c in cols) + "</tr>"
        for r in rows)
    page = (f"<!doctype html><meta charset=utf-8><meta name=viewport content='width=device-width'>"
            f"<title>Halvers {stamp}</title><style>body{{font:14px system-ui;margin:12px}}"
            f".w{{overflow-x:auto}}table{{border-collapse:collapse}}td,th{{border:1px solid #ccc;padding:4px 8px;"
            f"white-space:nowrap}}th{{background:#eee}}</style>"
            f"<h2>Horses halving in-play in {int(a.min_rate*100)}%+ of runs ({a.min_runs}+ runs, last {a.days} days) - {stamp}</h2>"
            f"<p>{len(rows)} horses. Historical frequencies, not tips. 18+ BeGambleAware.org</p>"
            f"<details{' open' if not rows else ''}><summary>Diagnostics</summary><pre style='white-space:pre-wrap'>{html.escape(diag_text)}</pre></details>"
            f"<div class=w><table><tr>{head}</tr>{body}</table></div>")
    with open(os.path.join(a.out_dir, "index.html"), "w", encoding="utf-8") as f:
        f.write(page)
    print(f"{len(rows)} horses written to {a.out_dir}/halvers_{stamp}.csv and index.html")


if __name__ == "__main__":
    main()
