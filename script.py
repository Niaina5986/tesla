#!/usr/bin/env python3

# ============================================================
# BOOM1000 - COLLECTEUR CUMULATIF
# M1 + TICKS + MICROSCOPIE DES 2 BOUGIES AVANT SPIKE
# ============================================================

import csv
import json
import os
import time
import math
import statistics
import logging

from pathlib import Path
from datetime import datetime, timezone
from websocket import create_connection


# ============================================================
# CONFIGURATION
# ============================================================

SYMBOL = os.getenv("DERIV_SYMBOL", "BOOM1000")

WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"

PAGE_SIZE = 5000

INITIAL_CANDLE_BACKFILL = int(
    os.getenv("INITIAL_CANDLE_BACKFILL", "20000")
)

INITIAL_TICK_BACKFILL = int(
    os.getenv("INITIAL_TICK_BACKFILL", "50000")
)

GRANULARITY = 60

BASELINE_CANDLES = 30

SPIKE_MULTIPLIER = 3.0

DATA = Path("data")

TICK_DIR = DATA / "ticks"

CANDLE_FILE = DATA / "boom1000_candles.csv"

SPIKE_FILE = DATA / "boom1000_spikes.csv"

PAIR_FILE = DATA / "boom1000_pairs.csv"

STAT_FILE = DATA / "boom1000_statistics.csv"

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()

CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s"
)


# ============================================================
# UTILITAIRES
# ============================================================

def fnum(x, default=0.0):

    try:
        y = float(x)

        return y if math.isfinite(y) else default

    except (TypeError, ValueError):
        return default


def safe_div(a, b):

    return a / b if b else 0.0


def mean(values):

    return statistics.mean(values) if values else 0.0


def median(values):

    return statistics.median(values) if values else 0.0


def utc_text(epoch):

    return datetime.fromtimestamp(
        int(epoch),
        timezone.utc
    ).strftime("%Y-%m-%d %H:%M:%S")


# ============================================================
# CSV
# ============================================================

def read_csv(path):

    if not path.exists():
        return []

    with path.open(
        "r",
        newline="",
        encoding="utf-8-sig"
    ) as file:

        return list(csv.DictReader(file))


def write_csv(path, rows, fields=None):

    path.parent.mkdir(
        parents=True,
        exist_ok=True
    )

    if not rows and not fields:
        return

    names = fields or list(rows[0].keys())

    temporary = path.with_suffix(
        path.suffix + ".tmp"
    )

    with temporary.open(
        "w",
        newline="",
        encoding="utf-8-sig"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=names,
            extrasaction="ignore"
        )

        writer.writeheader()

        writer.writerows(rows)

    temporary.replace(path)


# ============================================================
# DERIV WEBSOCKET
# ============================================================

def ws_connect():

    logging.info("Connexion Deriv...")

    return create_connection(
        WS_URL,
        timeout=45,
        enable_multithread=True,
        origin="https://app.deriv.com"
    )


def ws_request(ws, payload, req_id):

    payload = dict(payload)

    payload["req_id"] = req_id

    ws.send(json.dumps(payload))

    deadline = time.time() + 60

    while time.time() < deadline:

        data = json.loads(ws.recv())

        if data.get("req_id") != req_id:
            continue

        if "error" in data:

            error = data["error"]

            raise RuntimeError(
                f"Deriv {error.get('code')}: "
                f"{error.get('message')}"
            )

        return data

    raise TimeoutError(
        f"Timeout Deriv req_id={req_id}"
    )


# ============================================================
# HISTORIQUE BOUGIES
# ============================================================

def fetch_candle_page(
    ws,
    req_id,
    end="latest",
    start=None,
    count=PAGE_SIZE
):

    request = {

        "ticks_history": SYMBOL,

        "adjust_start_time": 1,

        "count": count,

        "end": str(end),

        "style": "candles",

        "granularity": GRANULARITY
    }

    if start is not None:

        request["start"] = int(start)

    data = ws_request(
        ws,
        request,
        req_id
    )

    result = []

    for candle in data.get("candles", []):

        row = {

            "epoch": int(candle["epoch"]),

            "open": fnum(candle["open"]),

            "high": fnum(candle["high"]),

            "low": fnum(candle["low"]),

            "close": fnum(candle["close"])
        }

        if row["high"] >= row["low"]:

            result.append(row)

    return sorted(
        result,
        key=lambda x: x["epoch"]
    )


def load_candles():

    rows = read_csv(CANDLE_FILE)

    result = {}

    for row in rows:

        try:

            epoch = int(row["epoch"])

            result[epoch] = {

                "epoch": epoch,

                "open": fnum(row["open"]),

                "high": fnum(row["high"]),

                "low": fnum(row["low"]),

                "close": fnum(row["close"])
            }

        except (KeyError, ValueError):

            continue

    return result


def save_candles(candle_map):

    rows = []

    for epoch, candle in sorted(candle_map.items()):

        rows.append({

            "epoch": epoch,

            "datetime_utc": utc_text(epoch),

            "open": candle["open"],

            "high": candle["high"],

            "low": candle["low"],

            "close": candle["close"]
        })

    write_csv(
        CANDLE_FILE,
        rows
    )


def collect_candles(ws, candle_map):

    req_id = 1

    # Mise à jour incrémentale
    if candle_map:

        cursor = max(candle_map) + GRANULARITY

        total_new = 0

        while True:

            page = fetch_candle_page(
                ws,
                req_id,
                end="latest",
                start=cursor
            )

            req_id += 1

            now_minute = int(time.time() // 60) * 60

            page = [
                c for c in page
                if c["epoch"] < now_minute
            ]

            fresh = [
                c for c in page
                if c["epoch"] not in candle_map
            ]

            for candle in fresh:

                candle_map[candle["epoch"]] = candle

            total_new += len(fresh)

            if len(page) < PAGE_SIZE or not page:
                break

            next_cursor = (
                max(c["epoch"] for c in page)
                + GRANULARITY
            )

            if next_cursor <= cursor:
                break

            cursor = next_cursor

        return total_new

    # Premier lancement : historique initial
    remaining = INITIAL_CANDLE_BACKFILL

    end = "latest"

    total = 0

    while remaining > 0:

        page = fetch_candle_page(
            ws,
            req_id,
            end=end,
            count=min(PAGE_SIZE, remaining)
        )

        req_id += 1

        now_minute = int(time.time() // 60) * 60

        page = [
            c for c in page
            if c["epoch"] < now_minute
        ]

        if not page:
            break

        for candle in page:

            candle_map[candle["epoch"]] = candle

        total += len(page)

        remaining -= len(page)

        oldest = min(
            c["epoch"] for c in page
        )

        end = str(oldest - GRANULARITY)

    return total


# ============================================================
# HISTORIQUE TICKS
# ============================================================

def fetch_tick_page(
    ws,
    req_id,
    end="latest",
    start=None,
    count=PAGE_SIZE
):

    request = {

        "ticks_history": SYMBOL,

        "adjust_start_time": 1,

        "count": count,

        "end": str(end),

        "style": "ticks"
    }

    if start is not None:

        request["start"] = int(start)

    data = ws_request(
        ws,
        request,
        req_id
    )

    history = data.get("history", {})

    times = history.get("times", [])

    prices = history.get("prices", [])

    result = [

        {
            "epoch": int(epoch),

            "price": fnum(price)
        }

        for epoch, price in zip(times, prices)

    ]

    return sorted(
        result,
        key=lambda x: x["epoch"]
    )


def tick_files():

    return sorted(
        TICK_DIR.glob("boom1000_ticks_*.csv")
    )


def load_latest_tick_state():

    files = tick_files()

    if not files:

        return None, set()

    rows = read_csv(files[-1])

    if not rows:

        return None, set()

    last_epoch = max(
        int(row["epoch"])
        for row in rows
    )

    overlap_keys = {

        (
            int(row["epoch"]),
            fnum(row["price"])
        )

        for row in rows

        if int(row["epoch"]) >= last_epoch - 2
    }

    return last_epoch, overlap_keys


def store_ticks(ticks):

    if not ticks:
        return 0

    TICK_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    by_month = {}

    for tick in ticks:

        month = datetime.fromtimestamp(
            tick["epoch"],
            timezone.utc
        ).strftime("%Y-%m")

        by_month.setdefault(
            month,
            []
        ).append(tick)

    added = 0

    for month, new_rows in by_month.items():

        path = TICK_DIR / (
            f"boom1000_ticks_{month}.csv"
        )

        existing = read_csv(path)

        merged = {

            (
                int(row["epoch"]),
                fnum(row["price"])
            ): {

                "epoch": int(row["epoch"]),

                "datetime_utc": utc_text(
                    int(row["epoch"])
                ),

                "price": fnum(row["price"])
            }

            for row in existing
        }

        for tick in new_rows:

            key = (
                int(tick["epoch"]),
                float(tick["price"])
            )

            if key not in merged:

                merged[key] = {

                    "epoch": key[0],

                    "datetime_utc": utc_text(
                        key[0]
                    ),

                    "price": key[1]
                }

                added += 1

        ordered = sorted(
            merged.values(),
            key=lambda x: x["epoch"]
        )

        write_csv(
            path,
            ordered
        )

    return added


def collect_ticks(ws):

    last_epoch, overlap_keys = (
        load_latest_tick_state()
    )

    req_id = 100

    collected = []

    # Premier lancement
    if last_epoch is None:

        remaining = INITIAL_TICK_BACKFILL

        end = "latest"

        while remaining > 0:

            page = fetch_tick_page(
                ws,
                req_id,
                end=end,
                count=min(PAGE_SIZE, remaining)
            )

            req_id += 1

            if not page:
                break

            collected.extend(page)

            remaining -= len(page)

            oldest = min(
                t["epoch"] for t in page
            )

            end = str(oldest - 1)

    # Collecte incrémentale
    else:

        cursor = last_epoch

        while True:

            page = fetch_tick_page(
                ws,
                req_id,
                end="latest",
                start=cursor
            )

            req_id += 1

            if not page:
                break

            for tick in page:

                key = (
                    tick["epoch"],
                    float(tick["price"])
                )

                if (
                    tick["epoch"] > last_epoch
                    or key not in overlap_keys
                ):

                    collected.append(tick)

            if len(page) < PAGE_SIZE:
                break

            next_cursor = (
                max(t["epoch"] for t in page) + 1
            )

            if next_cursor <= cursor:
                break

            cursor = next_cursor

    return collected


def load_all_ticks():

    rows = []

    for path in tick_files():

        for row in read_csv(path):

            try:

                rows.append({

                    "epoch": int(row["epoch"]),

                    "price": fnum(row["price"])

                })

            except (KeyError, ValueError):

                continue

    rows.sort(
        key=lambda x: x["epoch"]
    )

    return rows


# ============================================================
# ANALYSE DES TICKS PAR MINUTE
# ============================================================

def tick_minute_features(ticks):

    grouped = {}

    for tick in ticks:

        minute = (
            tick["epoch"] // 60
        ) * 60

        grouped.setdefault(
            minute,
            []
        ).append(tick["price"])

    result = {}

    for minute, prices in grouped.items():

        changes = [

            prices[i] - prices[i - 1]

            for i in range(1, len(prices))

        ]

        abs_changes = [
            abs(x) for x in changes
        ]

        result[minute] = {

            "tick_count": len(prices),

            "tick_first": prices[0],

            "tick_last": prices[-1],

            "tick_high": max(prices),

            "tick_low": min(prices),

            "tick_up_count": sum(
                1 for x in changes if x > 0
            ),

            "tick_down_count": sum(
                1 for x in changes if x < 0
            ),

            "tick_net_change": (
                prices[-1] - prices[0]
            ),

            "tick_avg_abs_change": mean(
                abs_changes
            ),

            "tick_max_abs_change": (
                max(abs_changes)
                if abs_changes else 0.0
            ),

            "tick_change_stdev": (
                statistics.pstdev(changes)
                if len(changes) > 1 else 0.0
            )
        }

    return result


# ============================================================
# ANALYSE DES BOUGIES
# ============================================================

def candle_metrics(c):

    o = c["open"]
    h = c["high"]
    l = c["low"]
    cl = c["close"]

    amplitude = max(0.0, h - l)

    body_signed = cl - o

    body = abs(body_signed)

    upper = max(
        0.0,
        h - max(o, cl)
    )

    lower = max(
        0.0,
        min(o, cl) - l
    )

    direction = (
        "GREEN" if body_signed > 0
        else "RED" if body_signed < 0
        else "DOJI"
    )

    return {

        "epoch": c["epoch"],

        "datetime_utc": utc_text(c["epoch"]),

        "open": o,

        "high": h,

        "low": l,

        "close": cl,

        "direction": direction,

        "amplitude": amplitude,

        "body": body,

        "body_signed": body_signed,

        "upper_wick": upper,

        "lower_wick": lower,

        "body_pct": safe_div(
            body,
            amplitude
        ) * 100,

        "upper_wick_pct": safe_div(
            upper,
            amplitude
        ) * 100,

        "lower_wick_pct": safe_div(
            lower,
            amplitude
        ) * 100,

        "close_position": safe_div(
            cl - l,
            amplitude
        )
    }


# ============================================================
# DÉTECTION SPIKE
# ============================================================

def detect_spike(candles, metrics, index):

    current = metrics[index]

    if current["direction"] != "GREEN":

        return False, 0.0

    previous_ranges = [

        metrics[j]["amplitude"]

        for j in range(
            max(0, index - BASELINE_CANDLES),
            index
        )

        if metrics[j]["amplitude"] > 0
    ]

    if len(previous_ranges) < 10:

        return False, 0.0

    threshold = (
        median(previous_ranges)
        * SPIKE_MULTIPLIER
    )

    return (
        current["amplitude"] >= threshold,
        threshold
    )


# ============================================================
# MICROSCOPIE DES 2 BOUGIES AVANT SPIKE
# ============================================================

def pair_metrics(
    m2,
    m1,
    outcome,
    candidate,
    tick_map
):

    a = candle_metrics(m2)

    b = candle_metrics(m1)

    r2 = a["amplitude"]

    r1 = b["amplitude"]

    overlap = max(

        0.0,

        min(a["high"], b["high"])
        - max(a["low"], b["low"])

    )

    state = (

        "EXPANSION" if r1 > r2

        else "COMPRESSION" if r1 < r2

        else "STABLE"
    )

    t2 = tick_map.get(m2["epoch"], {})

    t1 = tick_map.get(m1["epoch"], {})

    row = {

        "candidate_epoch": candidate["epoch"],

        "candidate_datetime_utc": utc_text(
            candidate["epoch"]
        ),

        "outcome": outcome,

        "candidate_amplitude": candidate["amplitude"],

        "candidate_body": candidate["body"],

        "datetime_minus_2": a["datetime_utc"],

        "datetime_minus_1": b["datetime_utc"],

        "direction_minus_2": a["direction"],

        "direction_minus_1": b["direction"],

        "signature": (
            f"{a['direction']}_{b['direction']}_{state}"
        ),

        "open_minus_2": a["open"],

        "high_minus_2": a["high"],

        "low_minus_2": a["low"],

        "close_minus_2": a["close"],

        "open_minus_1": b["open"],

        "high_minus_1": b["high"],

        "low_minus_1": b["low"],

        "close_minus_1": b["close"],

        "amplitude_minus_2": r2,

        "amplitude_minus_1": r1,

        "amplitude_change_pct": (
            (r1 - r2) / r2 * 100
            if r2 else 0.0
        ),

        "body_minus_2": a["body"],

        "body_minus_1": b["body"],

        "body_signed_minus_2": a["body_signed"],

        "body_signed_minus_1": b["body_signed"],

        "body_pct_minus_2": a["body_pct"],

        "body_pct_minus_1": b["body_pct"],

        "upper_wick_minus_2": a["upper_wick"],

        "upper_wick_minus_1": b["upper_wick"],

        "lower_wick_minus_2": a["lower_wick"],

        "lower_wick_minus_1": b["lower_wick"],

        "upper_wick_pct_minus_2": a["upper_wick_pct"],

        "upper_wick_pct_minus_1": b["upper_wick_pct"],

        "lower_wick_pct_minus_2": a["lower_wick_pct"],

        "lower_wick_pct_minus_1": b["lower_wick_pct"],

        "volatility_2_candles": statistics.pstdev(
            [r2, r1]
        ),

        "acceleration_proxy": (
            b["body_signed"] - a["body_signed"]
        ),

        "displacement": (
            b["close"] - a["close"]
        ),

        "jump": (
            b["open"] - a["close"]
        ),

        "overlap": overlap,

        "overlap_pct": (
            safe_div(overlap, min(r1, r2)) * 100
            if min(r1, r2) > 0 else 0.0
        ),

        "high_break": b["high"] > a["high"],

        "low_break": b["low"] < a["low"],

        "close_above_previous_high": (
            b["close"] > a["high"]
        ),

        "close_below_previous_low": (
            b["close"] < a["low"]
        ),

        "bullish_pressure": (
            a["lower_wick"] + b["lower_wick"]
        ),

        "bearish_pressure": (
            a["upper_wick"] + b["upper_wick"]
        ),

        # TICKS
        "tick_count_minus_2": t2.get("tick_count", 0),

        "tick_count_minus_1": t1.get("tick_count", 0),

        "tick_range_minus_2": (
            t2.get("tick_high", 0)
            - t2.get("tick_low", 0)
        ) if t2 else 0.0,

        "tick_range_minus_1": (
            t1.get("tick_high", 0)
            - t1.get("tick_low", 0)
        ) if t1 else 0.0,

        "tick_net_change_minus_2": (
            t2.get("tick_net_change", 0.0)
        ),

        "tick_net_change_minus_1": (
            t1.get("tick_net_change", 0.0)
        ),

        "tick_up_count_minus_2": (
            t2.get("tick_up_count", 0)
        ),

        "tick_up_count_minus_1": (
            t1.get("tick_up_count", 0)
        ),

        "tick_down_count_minus_2": (
            t2.get("tick_down_count", 0)
        ),

        "tick_down_count_minus_1": (
            t1.get("tick_down_count", 0)
        ),

        "tick_avg_abs_change_minus_2": (
            t2.get("tick_avg_abs_change", 0.0)
        ),

        "tick_avg_abs_change_minus_1": (
            t1.get("tick_avg_abs_change", 0.0)
        ),

        "tick_max_abs_change_minus_2": (
            t2.get("tick_max_abs_change", 0.0)
        ),

        "tick_max_abs_change_minus_1": (
            t1.get("tick_max_abs_change", 0.0)
        )
    }

    return row


# ============================================================
# ANALYSE HISTORIQUE COMPLET
# ============================================================

def build_analysis(candles, tick_map):

    ordered = [
        candles[e]
        for e in sorted(candles)
    ]

    metrics = [
        candle_metrics(c)
        for c in ordered
    ]

    spikes = []

    pairs = []

    for i in range(
        BASELINE_CANDLES,
        len(ordered)
    ):

        detected, threshold = detect_spike(
            ordered,
            metrics,
            i
        )

        candidate = dict(metrics[i])

        candidate["spike_threshold"] = threshold

        candidate["spike_multiplier"] = SPIKE_MULTIPLIER

        if detected:

            spikes.append(candidate)

        row = pair_metrics(

            ordered[i - 2],

            ordered[i - 1],

            "SPIKE" if detected else "NO_SPIKE",

            metrics[i],

            tick_map
        )

        row["spike_threshold"] = threshold

        pairs.append(row)

    candle_rows = [
        dict(m) for m in metrics
    ]

    return candle_rows, spikes, pairs


# ============================================================
# STATISTIQUES
# ============================================================

def build_statistics(pairs):

    groups = {}

    for row in pairs:

        groups.setdefault(
            row["signature"],
            []
        ).append(row)

    total = len(pairs)

    spike_total = sum(
        row["outcome"] == "SPIKE"
        for row in pairs
    )

    baseline = safe_div(
        spike_total,
        total
    ) * 100

    results = []

    for signature, items in sorted(groups.items()):

        spikes = [
            x for x in items
            if x["outcome"] == "SPIKE"
        ]

        rate = safe_div(
            len(spikes),
            len(items)
        ) * 100

        results.append({

            "signature": signature,

            "occurrences": len(items),

            "spikes": len(spikes),

            "no_spikes": len(items) - len(spikes),

            "spike_rate_pct": round(rate, 4),

            "overall_baseline_pct": round(
                baseline,
                4
            ),

            "difference_vs_baseline_pct": round(
                rate - baseline,
                4
            ),

            "avg_amplitude_minus_2": mean([
                x["amplitude_minus_2"]
                for x in items
            ]),

            "avg_amplitude_minus_1": mean([
                x["amplitude_minus_1"]
                for x in items
            ]),

            "avg_volatility": mean([
                x["volatility_2_candles"]
                for x in items
            ]),

            "avg_acceleration": mean([
                x["acceleration_proxy"]
                for x in items
            ]),

            "avg_displacement": mean([
                x["displacement"]
                for x in items
            ]),

            "avg_tick_count_minus_2": mean([
                x["tick_count_minus_2"]
                for x in items
            ]),

            "avg_tick_count_minus_1": mean([
                x["tick_count_minus_1"]
                for x in items
            ])
        })

    return results, baseline


# ============================================================
# TELEGRAM
# ============================================================

def send_telegram(message):

    if not TOKEN or not CHAT_ID:

        logging.info(
            "Telegram non configuré."
        )

        return

    import urllib.parse
    import urllib.request

    url = (
        f"https://api.telegram.org/bot{TOKEN}/sendMessage"
    )

    body = urllib.parse.urlencode({

        "chat_id": CHAT_ID,

        "text": message

    }).encode()

    request = urllib.request.Request(
        url,
        data=body,
        method="POST"
    )

    with urllib.request.urlopen(
        request,
        timeout=30
    ) as response:

        result = json.loads(
            response.read().decode()
        )

    if not result.get("ok"):

        raise RuntimeError(
            f"Telegram error: {result}"
        )


# ============================================================
# MAIN
# ============================================================

def main():

    DATA.mkdir(exist_ok=True)

    TICK_DIR.mkdir(exist_ok=True)

    candle_map = load_candles()

    ws = ws_connect()

    try:

        new_candles = collect_candles(
            ws,
            candle_map
        )

        new_ticks = collect_ticks(ws)

    finally:

        ws.close()

    save_candles(candle_map)

    new_ticks_count = store_ticks(
        new_ticks
    )

    all_ticks = load_all_ticks()

    tick_map = tick_minute_features(
        all_ticks
    )

    candle_rows, spikes, pairs = build_analysis(
        candle_map,
        tick_map
    )

    stats, baseline = build_statistics(
        pairs
    )

    write_csv(
        CANDLE_FILE,
        candle_rows
    )

    spike_fields = (
        list(candle_rows[0].keys())
        + ["spike_threshold", "spike_multiplier"]
        if candle_rows
        else [
            "epoch",
            "datetime_utc",
            "spike_threshold",
            "spike_multiplier"
        ]
    )

    write_csv(
        SPIKE_FILE,
        spikes,
        fields=spike_fields
    )

    write_csv(
        PAIR_FILE,
        pairs
    )

    write_csv(
        STAT_FILE,
        stats
    )

    message = (

        "🔬 BOOM1000 — COLLECTE CUMULATIVE M1\n\n"

        f"Bougies historiques : {len(candle_rows)}\n"

        f"Nouvelles bougies : {new_candles}\n"

        f"Ticks historiques : {len(all_ticks)}\n"

        f"Nouveaux ticks : {new_ticks_count}\n"

        f"Paires analysées : {len(pairs)}\n"

        f"Spikes détectés : {len(spikes)}\n"

        f"Taux global : {baseline:.2f}%\n\n"

        "CSV : candles, ticks mensuels, spikes, pairs, statistics\n"

        "Dossier persistant : data/"
    )

    logging.info("\n%s", message)

    send_telegram(message)


if __name__ == "__main__":

    main()