"""Fuel prices for Indian cities.

Data source: Shriram Finance's fuel-price API (unofficial, may change).
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import List

BASE = "https://apigw.shriramfinance.in/dts-web/lending/api/v2/fuel-prices/"
IST = timezone(timedelta(hours=5, minutes=30))
FUEL_TYPES = ("petrol", "diesel")
MAX_HISTORY_DAYS = 9  # API returns the last 10 days, including today


class FuelAPIError(Exception):
    """Raised when the fuel price API can't be reached or returns garbage."""


@dataclass
class PriceDay:
    date: date
    price: float
    change: float
    percent: float


@dataclass
class FuelReport:
    city: str
    fuel: str
    today: PriceDay
    history: List[PriceDay]  # previous days, newest first


def _post(endpoint: str, payload: dict) -> dict:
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
        raise FuelAPIError(f"API error {e.code} on {endpoint}: {e.read().decode()[:200]}") from e
    except urllib.error.URLError as e:
        raise FuelAPIError(f"Network error on {endpoint}: {e.reason}") from e
    except json.JSONDecodeError as e:
        raise FuelAPIError(f"Invalid JSON from {endpoint}") from e
    if not body.get("success"):
        raise FuelAPIError(f"API returned failure on {endpoint}: {body}")
    return body


def _to_ist_date(ts: str) -> date:
    # API sends IST midnight expressed in UTC, e.g. 2026-12-11T18:30:00Z -> 12 Dec
    return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone(IST).date()


def get_report(city: str, fuel: str = "petrol", days: int = 0) -> FuelReport:
    """Today's price for `city`, plus up to `days` previous days."""
    city = city.strip().title()
    if fuel not in FUEL_TYPES:
        raise ValueError(f"fuel must be one of {FUEL_TYPES}")

    today_ist = datetime.now(IST).date()
    cur = _post("price-comparison", {"date": today_ist.isoformat(), "fuel_type": fuel, "cities": [city]})
    if not cur.get("data"):
        raise FuelAPIError(f"No data for city '{city}'. Check the spelling.")
    c = cur["data"][0]
    today = PriceDay(
        date=_to_ist_date(c["latest_price_date"]),
        price=float(c["latest_price"]),
        change=float(c["price_change"]),
        percent=float(c["percent_change"]),
    )

    history: List[PriceDay] = []
    if days > 0:
        hist = _post("last-10-days", {"fuel_type": fuel, "city": city})
        for h in hist.get("data", []):
            d = _to_ist_date(h["date"])
            if d < today.date:
                history.append(PriceDay(d, float(h["price"]), float(h["price_change"]), float(h["percent_change"])))
        history = history[:days]

    return FuelReport(city=c.get("city", city), fuel=fuel, today=today, history=history)
