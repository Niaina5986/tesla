import json
import csv
import os
import math
import statistics
import urllib.request
import urllib.parse
import websocket

from datetime import datetime, timezone

# ==========================================
# CONFIGURATION
# ==========================================

URL = "wss://api.derivws.com/trading/v1/options/ws/public"

SYMBOL = "BOOM1000"
CANDLE_COUNT = 5000

SPIKE_MULTIPLIER = 3.0

PRE_SPIKE = 30
POST_SPIKE = 15

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")


# ==========================================
# CONNEXION DERIV
# ==========================================

def receive(ws, req_id):

    while True:

        data = json.loads(ws.recv())

        if data.get("error"):
            raise Exception(data["error"])

        if data.get("req_id") == req_id:
            return data


def get_candles():

    print("Connexion Deriv...")

    ws = websocket.create_connection(
        URL,
        timeout=60
    )

    try:

        print("Connexion réussie")

        # Recherche du symbole
        ws.send(json.dumps({
            "active_symbols": "brief",
            "req_id": 1
        }))

        response = receive(ws, 1)

        symbols = response.get("active_symbols", [])

        symbol = None

        for item in symbols:

            name = str(
                item.get("underlying_symbol_name", "")
            ).upper()

            code = str(
                item.get("underlying_symbol", "")
            ).upper()

            if SYMBOL in name or SYMBOL in code:
                symbol = item.get("underlying_symbol")
                break

        if not symbol:
            raise Exception("BOOM1000 introuvable")

        print("Symbole :", symbol)

        # Récupération historique M1
        ws.send(json.dumps({
            "ticks_history": symbol,
            "end": "latest",
            "count": CANDLE_COUNT,
            "style": "candles",
            "granularity": 60,
            "req_id": 2
        }))

        response = receive(ws, 2)

        candles = response.get("candles", [])

        if not candles:
            raise Exception("Aucune bougie reçue")

        print("Bougies reçues :", len(candles))

        return candles

    finally:
        ws.close()


# ==========================================
# OUTILS
# ==========================================

def safe_div(a, b):

    if b == 0:
        return 0

    return a / b


def average(values):

    if not values:
        return 0

    return sum(values) / len(values)


def median(values):

    if not values:
        return 0

    return statistics.median(values)


def stddev(values):

    if len(values) < 2:
        return 0

    return statistics.stdev(values)


def candle_time(epoch):

    return datetime.fromtimestamp(
        int(epoch),
        timezone.utc
    ).strftime("%Y-%m-%d %H:%M:%S")


# ==========================================
# ANALYSE INDIVIDUELLE
# ==========================================

def analyze_candles(candles):

    results = []

    for i, candle in enumerate(candles):

        o = float(candle["open"])
        h = float(candle["high"])
        l = float(candle["low"])
        c = float(candle["close"])

        amplitude = max(0, h - l)

        body = abs(c - o)

        upper_wick = max(
            0,
            h - max(o, c)
        )

        lower_wick = max(
            0,
            min(o, c) - l
        )

        if c > o:
            direction = "GREEN"

        elif c < o:
            direction = "RED"

        else:
            direction = "DOJI"

        previous = results[-1] if results else None

        price_change = (
            c - previous["close"]
            if previous else 0
        )

        returns = [
            safe_div(
                results[j]["close"] -
                results[j-1]["close"],
                results[j-1]["close"]
            ) * 100

            for j in range(
                max(1, i - 29),
                i + 1
            )
        ]

        previous_ranges = [
            x["range"]
            for x in results[-30:]
        ]

        previous_bodies = [
            x["body"]
            for x in results[-30:]
        ]

        avg_range = average(previous_ranges)

        avg_body = average(previous_bodies)

        median_range = median(previous_ranges)

        median_body = median(previous_bodies)

        range_ratio = safe_div(
            amplitude,
            median_range
        )

        body_ratio = safe_div(
            body,
            median_body
        )

        # Accélération : variation de la variation
        previous_change = (
            previous["price_change"]
            if previous else 0
        )

        acceleration = (
            price_change - previous_change
        )

        # Volatilité historique
        volatility = stddev(returns)

        # Compression / expansion
        compression = (
            "COMPRESSION"
            if avg_range > 0 and amplitude < avg_range * 0.5
            else "NORMAL"
        )

        expansion = (
            "EXPANSION"
            if avg_range > 0 and amplitude > avg_range * 1.5
            else "NORMAL"
        )

        row = {

            "epoch": int(candle["epoch"]),

            "time_utc": candle_time(
                candle["epoch"]
            ),

            "open": o,
            "high": h,
            "low": l,
            "close": c,

            "direction": direction,

            "range": amplitude,
            "body": body,

            "upper_wick": upper_wick,
            "lower_wick": lower_wick,

            "body_percent": safe_div(
                body,
                amplitude
            ) * 100,

            "upper_wick_percent": safe_div(
                upper_wick,
                amplitude
            ) * 100,

            "lower_wick_percent": safe_div(
                lower_wick,
                amplitude
            ) * 100,

            "price_change": price_change,

            "acceleration": acceleration,

            "average_range_30": avg_range,

            "average_body_30": avg_body,

            "median_range_30": median_range,

            "median_body_30": median_body,

            "range_ratio": range_ratio,

            "body_ratio": body_ratio,

            "volatility_30": volatility,

            "compression": compression,

            "expansion": expansion,

            "spike": False
        }

        # Détection du spike vert
        if (
            direction == "GREEN"
            and len(previous_ranges) >= 10
            and median_range > 0
            and amplitude >= median_range * SPIKE_MULTIPLIER
        ):

            row["spike"] = True

        results.append(row)

    return results


# ==========================================
# SEQUENCES DE BOUGIES
# ==========================================

def add_sequences(rows):

    red_count = 0
    green_count = 0

    for row in rows:

        if row["direction"] == "RED":

            red_count += 1
            green_count = 0

        elif row["direction"] == "GREEN":

            green_count += 1
            red_count = 0

        else:

            red_count = 0
            green_count = 0

        row["consecutive_red"] = red_count
        row["consecutive_green"] = green_count

    return rows


# ==========================================
# ANALYSE AVANT ET APRES SPIKE
# ==========================================

def analyze_spikes(rows):

    events = []

    for i, row in enumerate(rows):

        if not row["spike"]:
            continue

        before = rows[
            max(0, i - PRE_SPIKE):i
        ]

        after = rows[
            i + 1:i + 1 + POST_SPIKE
        ]

        red = sum(
            x["direction"] == "RED"
            for x in before
        )

        green = sum(
            x["direction"] == "GREEN"
            for x in before
        )

        before_ranges = [
            x["range"] for x in before
        ]

        before_bodies = [
            x["body"] for x in before
        ]

        before_volatility = [
            x["volatility_30"] for x in before
        ]

        event = {

            "spike_time": row["time_utc"],

            "spike_epoch": row["epoch"],

            "spike_open": row["open"],

            "spike_high": row["high"],

            "spike_low": row["low"],

            "spike_close": row["close"],

            "spike_range": row["range"],

            "spike_body": row["body"],

            "spike_upper_wick": row["upper_wick"],

            "spike_lower_wick": row["lower_wick"],

            "spike_ratio": row["range_ratio"],

            "before_candles": len(before),

            "before_red": red,

            "before_green": green,

            "before_doji": len(before) - red - green,

            "before_average_range": average(
                before_ranges
            ),

            "before_median_range": median(
                before_ranges
            ),

            "before_average_body": average(
                before_bodies
            ),

            "before_average_volatility": average(
                before_volatility
            ),

            "before_max_red_sequence": max(
                [x["consecutive_red"] for x in before],
                default=0
            ),

            "after_candles": len(after),

            "after_average_range": average(
                [x["range"] for x in after]
            ),

            "after_green": sum(
                x["direction"] == "GREEN"
                for x in after
            ),

            "after_red": sum(
                x["direction"] == "RED"
                for x in after
            )
        }

        events.append(event)

    return events


# ==========================================
# EXPORT CSV
# ==========================================

def export_csv(rows, events):

    # CSV 1 : Toutes les bougies
    with open(
        "boom1000_candles.csv",
        "w",
        newline="",
        encoding="utf-8"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=rows[0].keys()
        )

        writer.writeheader()
        writer.writerows(rows)

    # CSV 2 : Analyse des spikes
    if events:

        with open(
            "boom1000_spikes.csv",
            "w",
            newline="",
            encoding="utf-8"
        ) as file:

            writer = csv.DictWriter(
                file,
                fieldnames=events[0].keys()
            )

            writer.writeheader()
            writer.writerows(events)

    else:

        with open(
            "boom1000_spikes.csv",
            "w",
            newline="",
            encoding="utf-8"
        ) as file:

            file.write("spike_time,spike_range\n")

    # CSV 3 : Statistiques globales
    red = sum(
        x["direction"] == "RED"
        for x in rows
    )

    green = sum(
        x["direction"] == "GREEN"
        for x in rows
    )

    doji = len(rows) - red - green

    stats = [

        ["total_candles", len(rows)],
        ["red_candles", red],
        ["green_candles", green],
        ["doji_candles", doji],
        ["total_spikes", len(events)],
        ["average_range", average([x["range"] for x in rows])],
        ["average_body", average([x["body"] for x in rows])],
        ["average_upper_wick", average([x["upper_wick"] for x in rows])],
        ["average_lower_wick", average([x["lower_wick"] for x in rows])],
        ["average_volatility", average([x["volatility_30"] for x in rows])]

    ]

    with open(
        "boom1000_statistics.csv",
        "w",
        newline="",
        encoding="utf-8"
    ) as file:

        writer = csv.writer(file)

        writer.writerow(["metric", "value"])
        writer.writerows(stats)

    print("\nCSV CREES AVEC SUCCES")


# ==========================================
# TELEGRAM
# ==========================================

def telegram_send(message):

    if not BOT_TOKEN or not CHAT_ID:

        print("Telegram non configuré")
        return

    url = (
        f"https://api.telegram.org/"
        f"bot{BOT_TOKEN}/sendMessage"
    )

    data = urllib.parse.urlencode({

        "chat_id": CHAT_ID,

        "text": message

    }).encode()

    request = urllib.request.Request(
        url,
        data=data
    )

    try:

        with urllib.request.urlopen(
            request,
            timeout=20
        ) as response:

            print("Telegram :", response.status)

    except Exception as e:

        print("Erreur Telegram :", e)


# ==========================================
# RAPPORT TELEGRAM
# ==========================================

def create_report(rows, events):

    latest = rows[-1]

    total = len(rows)

    red = sum(
        x["direction"] == "RED"
        for x in rows
    )

    green = sum(
        x["direction"] == "GREEN"
        for x in rows
    )

    latest_spike = (
        events[-1]["spike_time"]
        if events else "Aucun"
    )

    message = f"""
📊 BOOM1000 M1 - RAPPORT

🕒 Actualisation :
{datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M UTC")}

📈 DONNEES
Bougies analysées : {total}
Bougies rouges : {red}
Bougies vertes : {green}

🔍 DERNIERE BOUGIE
Heure : {latest["time_utc"]}
Direction : {latest["direction"]}
Open : {latest["open"]}
High : {latest["high"]}
Low : {latest["low"]}
Close : {latest["close"]}

Amplitude : {latest["range"]}
Corps : {latest["body"]}
Mèche haute : {latest["upper_wick"]}
Mèche basse : {latest["lower_wick"]}

Volatilité : {latest["volatility_30"]:.6f}
Accélération : {latest["acceleration"]:.6f}

Bougies rouges consécutives :
{latest["consecutive_red"]}

Bougies vertes consécutives :
{latest["consecutive_green"]}

🚀 SPIKES
Spikes détectés : {len(events)}
Dernier spike : {latest_spike}

⚙️ Seuil de détection :
{SPIKE_MULTIPLIER} x médiane des amplitudes précédentes

Analyse automatique BOOM1000.
"""

    return message


# ==========================================
# EXECUTION
# ==========================================

def main():

    print("================================")
    print(" BOOM1000 M1 ANALYZER")
    print("================================")

    candles = get_candles()

    rows = analyze_candles(candles)

    rows = add_sequences(rows)

    events = analyze_spikes(rows)

    export_csv(rows, events)

    report = create_report(rows, events)

    print(report)

    telegram_send(report)

    print("\nANALYSE TERMINEE")


if __name__ == "__main__":

    try:
        main()

    except Exception as e:

        print("ERREUR GENERALE :", repr(e))

        telegram_send(
            "⚠️ ERREUR BOOM1000 ANALYZER\n\n"
            + repr(e)
        )

        raise