#!/usr/bin/env python3
"""Print today's fuel price and the past N days for an Indian city.

Data source: Shriram Finance's fuel-price API (unofficial, may change).
Standard library only, no pip installs needed.

Usage:
    python3 fuel_price.py                       # Chennai, petrol, 7 days
    python3 fuel_price.py --city Bengaluru --fuel diesel --days 5
"""
import argparse
import json
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

BASE = "https://apigw.shriramfinance.in/dts-web/lending/api/v2/fuel-prices/"
IST = timezone(timedelta(hours=5, minutes=30))


def post(endpoint, payload):
    req = urllib.request.Request(
        BASE + endpoint,
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64)",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            body = json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        sys.exit(f"API error {e.code} on {endpoint}: {e.read().decode()[:200]}")
    except urllib.error.URLError as e:
        sys.exit(f"Network error on {endpoint}: {e.reason}")
    if not body.get("success"):
        sys.exit(f"API returned failure on {endpoint}: {body}")
    return body


def to_ist_date(ts):
    # API sends IST midnight expressed in UTC, e.g. 2026-12-11T18:30:00Z -> 12 Dec
    dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
    return dt.astimezone(IST).date()


def fmt_change(change, pct):
    if change > 0:
        arrow = "▲"
    elif change < 0:
        arrow = "▼"
    else:
        return "no change"
    return f"{arrow} {change:+.2f} ({pct:+.2f}%)"


def print_table(headers, rows):
    widths = [max(len(str(x)) for x in col) for col in zip(headers, *rows)]
    line = "+" + "+".join("-" * (w + 2) for w in widths) + "+"
    def row_str(r):
        return "| " + " | ".join(str(c).ljust(w) for c, w in zip(r, widths)) + " |"
    print(line)
    print(row_str(headers))
    print(line)
    for r in rows:
        print(row_str(r))
    print(line)


def main():
    ap = argparse.ArgumentParser(description="Fuel price today + past days")
    ap.add_argument("--city", default="Chennai")
    ap.add_argument("--fuel", default="petrol", choices=["petrol", "diesel"])
    ap.add_argument("--days", type=int, default=7, help="past days to show (max 9)")
    args = ap.parse_args()
    city = args.city.strip().title()

    today = datetime.now(IST).date()

    # 1) Today's price
    cur = post("price-comparison", {
        "date": today.isoformat(),
        "fuel_type": args.fuel,
        "cities": [city],
    })
    if not cur.get("data"):
        sys.exit(f"No data for city '{city}'. Check spelling.")
    c = cur["data"][0]

    # 2) History (API returns the last 10 days, newest first)
    hist = post("last-10-days", {"fuel_type": args.fuel, "city": city})
    history = hist.get("data", [])

    print(f"\n{args.fuel.title()} price in {c['city']} (₹/litre)\n")
    print_table(
        ["Today", "Price", "vs previous day"],
        [[to_ist_date(c["latest_price_date"]).strftime("%a %d %b %Y"),
          f"₹ {c['latest_price']:.2f}",
          fmt_change(c["price_change"], c["percent_change"])]],
    )

    latest = to_ist_date(c["latest_price_date"])
    past = [h for h in history if to_ist_date(h["date"]) < latest][: args.days]
    print(f"\nPast {len(past)} days\n")
    print_table(
        ["Date", "Price", "Change"],
        [[to_ist_date(h["date"]).strftime("%a %d %b %Y"),
          f"₹ {h['price']:.2f}",
          fmt_change(h["price_change"], h["percent_change"])] for h in past],
    )
    print()


if __name__ == "__main__":
    main()
