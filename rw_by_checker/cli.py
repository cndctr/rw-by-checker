import argparse
import requests
from bs4 import BeautifulSoup
import csv
from datetime import datetime
from colorama import Fore, Style, init
from pathlib import Path
import json
import os
import re
import sys


def _resolve_data_dir() -> Path:
    # Frozen (PyInstaller onefile/onedir): data is unpacked under
    # sys._MEIPASS, not next to cli.py in the source tree.
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bundled = Path(meipass) / "rw_by_checker" / "data"
            if bundled.is_dir():
                return bundled
        return Path(sys.executable).parent / "data"
    return Path(__file__).parent / "data"


DATA_DIR = _resolve_data_dir()


def load_preset(preset_name, filename="presets.json"):
    filepath = DATA_DIR / filename
    with open(filepath, encoding="utf-8") as f:
        data = json.load(f)
    return data.get(preset_name)


init(autoreset=True)

def load_city_codes(filename="cities.csv"):
    filepath = DATA_DIR / filename
    codes = {}
    with open(filepath, newline="", encoding="utf-8") as f:
        reader = csv.DictReader(f)
        for row in reader:
            codes[row["City_alias"]] = row
    return codes

def build_url(from_city, to_city, date, codes):
    from_row = codes[from_city]
    to_row = codes[to_city]

    return (
        "https://pass.rw.by/ru/route/"
        f"?from={from_row['City']}"
        f"&from_exp={from_row['exp_code']}"
        f"&from_esr={from_row['esr_code']}"
        f"&to={to_row['City']}"
        f"&to_exp={to_row['exp_code']}"
        f"&to_esr={to_row['esr_code']}"
        f"&front_date={date.strftime('%d+%b+%Y')}"
        f"&date={date.strftime('%Y-%m-%d')}"
    )

def parse_price_value(text: str) -> float | None:
    try:
        return float(text.replace(",", "."))
    except ValueError:
        return None


def parse_trains(html, filter_types=None, filter_selling=None):
    soup = BeautifulSoup(html, "html.parser")
    trains = []
    for row in soup.select(".sch-table__row"):
        train_type = row.get("data-train-type")
        selling = row.get("data-ticket_selling_allowed")

        if filter_types and train_type not in filter_types:
            continue
        if filter_selling is not None and selling != filter_selling:
            continue

        number = row.get("data-train-number")
        dep_time = row.select_one(".train-from-time").text.strip()
        arr_time = row.select_one(".train-to-time").text.strip()
        dep_station = row.select_one(".train-from-name").text.strip()
        arr_station = row.select_one(".train-to-name").text.strip()

        # classservice codes (2П, 2Ж, ...) from the embedded price_multi
        # blob, order-aligned with the .sch-table__t-items below; needed
        # to match tariffs returned by the car_places endpoint.
        t_items = row.select(".sch-table__t-item.has-quant")
        blob_el = row.select_one("input.js-sch-item-route")
        classservices = (
            re.findall(r's:12:"classservice";s:\d+:"([^"]*)"', blob_el.get("value") or "")
            if blob_el else []
        )
        if len(classservices) != len(t_items):
            classservices = [None] * len(t_items)

        # Station exp codes for the car_places endpoint (data-train-info).
        from_code = to_code = None
        wrap = row.find_parent(class_="sch-table__row-wrap")
        if wrap and wrap.get("data-train-info"):
            try:
                info = json.loads(wrap["data-train-info"])
                from_code, to_code = info.get("from"), info.get("to")
            except (json.JSONDecodeError, TypeError):
                pass

        tickets = []
        last_name_by_car_type = {}
        for idx, t in enumerate(t_items):
            # Empty .sch-table__t-name = next service class within the same
            # car-type (e.g. 722Б: 2Ю named Сидячий, then 2Р/2Ж unnamed),
            # so inherit the last shown name for that data-car-type.
            anchor = t.select_one("a.sch-table__t-quant")
            car_type = anchor.get("data-car-type") if anchor else None
            raw_name = t.select_one(".sch-table__t-name").text.strip()
            if raw_name:
                last_name_by_car_type[car_type] = raw_name
            t_name = raw_name or last_name_by_car_type.get(car_type) or "Неизвестный тип"
            # <i class="quantity-tag svg-tag-special"> inside the quantity
            # link means this aggregated entry *contains* wheelchair
            # places (is_special=1 in price_multi). The SSR page merges
            # the normal and disabled tariffs of the same classservice
            # into one entry, so the split is resolved later via the
            # car_places endpoint (resolve_special_tickets).
            special = t.select_one("i.svg-tag-special") is not None
            qty = t.select_one("a span").text.strip()

            raw_costs = [c.text.strip() for c in t.select(".ticket-cost")]
            price_values = [parse_price_value(c) for c in raw_costs if parse_price_value(c) is not None]
            min_price = min(price_values) if price_values else None

            currencies = [c.text.strip() for c in t.select(".ticket-currency")]
            currency = ""
            if raw_costs:
                price_str = "/".join(raw_costs)
                if currencies:
                    currency = "/".join(sorted(set(currencies)))
                    price_str = f"{price_str} {currency}"
            else:
                price_str = "—"

            tickets.append({
                "type": t_name,
                "seats": qty,
                "price": price_str,
                "min_price": min_price,
                "special": special,
                "has_special": False,
                "currency": currency,
                "classservice": classservices[idx],
                "car_type": car_type,
                "from_time_unix": anchor.get("data-from-time-unix") if anchor else None,
            })


        trains.append({
            "number": number,
            "train_type": train_type,
            "selling": selling,
            "dep_time": dep_time,
            "arr_time": arr_time,
            "departure": f"{dep_time} {dep_station}",
            "arrival": f"{arr_time} {arr_station}",
            "from_code": from_code,
            "to_code": to_code,
            "tickets": tickets
        })
    return trains

def _fetch_car_place_tariffs(train, ticket, date_str, cache):
    key = (train["number"], ticket["car_type"], ticket["from_time_unix"])
    if key not in cache:
        tariffs = None
        if train.get("from_code") and train.get("to_code") and ticket.get("from_time_unix"):
            try:
                resp = requests.get(
                    "https://pass.rw.by/ru/ajax/route/car_places/",
                    params={
                        "from": train["from_code"],
                        "to": train["to_code"],
                        "date": date_str,
                        "train_number": train["number"],
                        "car_type": ticket["car_type"],
                        "apply_modificator": "",
                        "from_time": ticket["from_time_unix"],
                    },
                    timeout=15,
                )
                resp.raise_for_status()
                data = resp.json()
                if isinstance(data, dict) and isinstance(data.get("tariffs"), list):
                    tariffs = data["tariffs"]
            except (requests.RequestException, ValueError):
                tariffs = None
        cache[key] = tariffs
    return cache[key]


def resolve_special_tickets(trains, date_str):
    """Split SSR-aggregated special entries into buyable vs disabled-only.

    The search page merges the normal and wheelchair tariffs of one
    classservice into a single entry flagged with svg-tag-special
    (e.g. 862Б: 157 = 143 buyable 2П + 14 disabled 2П). The car_places
    endpoint the site modal uses returns them as separate tariffs, so
    match by classservice/typeAbbr and split the seat count. On any
    mismatch keep the entry whole, flagged has_special (mixed).
    """
    cache = {}
    for train in trains:
        resolved = []
        for ticket in train["tickets"]:
            if not ticket["special"]:
                resolved.append(ticket)
                continue

            tariffs = _fetch_car_place_tariffs(train, ticket, date_str, cache)
            matched = [
                t for t in (tariffs or [])
                if ticket["classservice"] and t.get("typeAbbr") == ticket["classservice"]
            ]
            sides = [
                ([t for t in matched if not t.get("is_car_for_disabled")], False),
                ([t for t in matched if t.get("is_car_for_disabled")], True),
            ]
            counts = [
                sum(c.get("totalPlaces") or 0 for t in side for c in t.get("cars") or [])
                for side, _ in sides
            ]
            try:
                total = int(ticket["seats"])
            except ValueError:
                total = None

            if total is None or sum(counts) != total or not any(counts):
                resolved.append({**ticket, "special": False, "has_special": True})
                continue

            for (side_tariffs, is_special), count in zip(sides, counts):
                if not count:
                    continue
                prices = [t.get("price_byn") for t in side_tariffs if t.get("price_byn")]
                price_values = [v for v in (parse_price_value(p) for p in prices) if v is not None]
                price_str = ticket["price"]
                min_price = ticket["min_price"]
                if prices:
                    price_str = prices[0] + (f" {ticket['currency']}" if ticket["currency"] else "")
                    min_price = min(price_values) if price_values else None
                resolved.append({
                    **ticket,
                    "seats": str(count),
                    "price": price_str,
                    "min_price": min_price,
                    "special": is_special,
                    "has_special": False,
                })
        train["tickets"] = resolved
    return trains


def filter_by_price_range(trains, price_range):
    if not price_range:
        return trains

    def in_range(price):
        if price is None:
            return False
        if price_range == "cheap":
            return price < 10
        if price_range == "normal":
            return 10 <= price <= 20
        if price_range == "expensive":
            return price > 20
        return True

    filtered = []
    for t in trains:
        keep = False
        for ticket in t["tickets"]:
            if in_range(ticket["min_price"]):
                keep = True
                break
        if keep:
            filtered.append(t)
    return filtered


def list_train_types(html):
    soup = BeautifulSoup(html, "html.parser")
    types = {row.get("data-train-type") for row in soup.select(".sch-table__row")}
    types = {t for t in types if t}  # drop None
    return sorted(types)


def train_icon(train_type: str) -> str:
    icons = {
        "international": "🌍",
        "regional_business": "💼",
        "interregional_economy": "🚆",
        "interregional_business": "🚄",
        "regional_economy": "🚌",
    }
    return icons.get(train_type, "❓")

def time_to_category(dep_time: str) -> str:
    """Return Ночь, Утро, День, Вечер by departure time"""
    dt = datetime.strptime(dep_time, "%H:%M")
    h = dt.hour
    if 0 <= h < 6:
        return "Ночь"
    elif 6 <= h < 12:
        return "Утро"
    elif 12 <= h < 18:
        return "День"
    else:
        return "Вечер"

def print_trains_grouped(trains):
    grouped = {"Ночь": [], "Утро": [], "День": [], "Вечер": []}
    for t in trains:
        cat = time_to_category(t["dep_time"])
        grouped[cat].append(t)

    for section, items in grouped.items():
        if not items:
            continue
        print(f"\n=== {section} ===")
        for t in items:
            if t["train_type"] in ("international", "regional_business"):
                header_color = Fore.BLUE + Style.BRIGHT
            else:
                header_color = Style.RESET_ALL

            icon = train_icon(t["train_type"])
            header = (
                f"{icon} Поезд {t['number']} "
                f"{t['departure']} → {t['arrival']}"
            )
            if t["selling"] == "false":
                header += " ❌"
            buyable = [tk for tk in t["tickets"] if not tk["special"]]
            special_tickets = [tk for tk in t["tickets"] if tk["special"]]
            if special_tickets and not buyable:
                header += " ♿ только спец. места"
            print(f"{header_color}{header}{Style.RESET_ALL}")

            for ticket in buyable:
                if ticket["type"] == "Сидячий":
                    ticket_color = Fore.GREEN + Style.BRIGHT
                else:
                    ticket_color = Style.RESET_ALL

                mixed = " ♿ вкл. спец. места" if ticket.get("has_special") else ""
                print(
                    f"  {ticket_color}{ticket['type']}: "
                    f"{ticket['seats']} мест, {ticket['price']}{Style.RESET_ALL}{mixed}"
                )

            if special_tickets:
                print(f"  {Fore.YELLOW}♿ Спец. места (не продаются):{Style.RESET_ALL}")
                for ticket in special_tickets:
                    print(
                        f"    {ticket['type']}: "
                        f"{ticket['seats']} мест, {ticket['price']}"
                    )

def main():
    # Windows consoles may default to cp866/cp1251; output contains
    # Russian text and emoji. Fail soft on non-reconfigurable streams.
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except (AttributeError, ValueError):
        pass
    parser = argparse.ArgumentParser(description="RW.BY train seat checker")
    parser.add_argument("--from-city", dest="from_city", help="From city alias (see cities.csv)")
    parser.add_argument("--to-city", dest="to_city", help="To city alias (see cities.csv)")
    parser.add_argument("--date", help="Travel date in YYYY-MM-DD")
    parser.add_argument("--train-types", dest="train_types", help="Filter by train types, comma-separated")
    parser.add_argument("--selling", choices=["true", "false"], help="Filter by ticket selling allowed")
    parser.add_argument("--price-range", choices=["cheap", "normal", "expensive"], help="Filter by price category")
    parser.add_argument("--list-types", action="store_true", help="List available train types in response and exit")
    parser.add_argument("--preset", help="Name of preset from presets.json")
    parser.add_argument("--list-presets", action="store_true", help="List all available presets from presets.json and exit")

    args = parser.parse_args()

    # Apply preset AFTER parsing args
    preset_data = None
    if args.preset:
        preset_data = load_preset(args.preset)
        if not preset_data:
            print(f"Preset '{args.preset}' not found.")
            return
        for key, value in preset_data.items():
            arg_key = key.replace("-", "_")
            if getattr(args, arg_key) is None:
                setattr(args, arg_key, value)


    if args.list_presets:
        presets_path = DATA_DIR / "presets.json"
        if not presets_path.exists():
            print("No presets.json found.")
            return
        with open(presets_path, encoding="utf-8") as f:
            data = json.load(f)
        print("Available presets:")
        for name, values in data.items():
            pretty = ", ".join(f"{k}={v}" for k, v in values.items())
            print(f"  {name}: {pretty}")
        return


    if not args.from_city or not args.to_city or not args.date:
        print("Error: --from, --to and --date are required (either directly or via preset).")
        return

    codes = load_city_codes()
    date = datetime.strptime(args.date, "%Y-%m-%d")
    url = build_url(args.from_city, args.to_city, date, codes)

    resp = requests.get(url)
    resp.raise_for_status()

    if args.list_types:
        types = list_train_types(resp.text)
        print("Train types found in response:")
        for t in types:
            print("  -", t)
        return

    filter_types = None
    if args.train_types:
        if isinstance(args.train_types, list):  # from preset JSON
            filter_types = set(args.train_types)
        else:
            filter_types = set(t.strip() for t in args.train_types.split(","))

    trains = parse_trains(resp.text, filter_types=filter_types, filter_selling=args.selling)
    trains = resolve_special_tickets(trains, args.date)
    trains = filter_by_price_range(trains, args.price_range)

    if not trains:
        print("No trains available with this criteria")
        return

    print_trains_grouped(trains)


if __name__ == "__main__":
    main()
