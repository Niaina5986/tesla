import os
import json
import time
import csv
import statistics
import urllib.request
import urllib.parse

from datetime import datetime, timezone
from websocket import create_connection


# ============================================================
# 1. CONFIGURATION
# ============================================================

SYMBOL = "BOOM1000"

GRANULARITY = 60
CANDLE_COUNT = 2000

SPIKE_MULTIPLIER = 3.0
BASELINE_CANDLES = 30
MIN_BASELINE = 10

DERIV_WS = (
    "wss://api.derivws.com/trading/v1/options/ws/public"
)

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

CSV_MICRO = "prespike_microscopic.csv"
CSV_SCENARIOS = "prespike_scenarios.csv"
CSV_COMPARE = "prespike_comparison.csv"
CSV_STATS = "prespike_statistics.csv"


# ============================================================
# 2. OUTILS MATHEMATIQUES
# ============================================================

def safe_div(a, b):

    if abs(b) < 1e-12:
        return 0.0

    return a / b


def percentage(new, old):

    if abs(old) < 1e-12:
        return 0.0

    return ((new - old) / abs(old)) * 100


def mean(values):

    return statistics.mean(values) if values else 0.0


def median(values):

    return statistics.median(values) if values else 0.0


def stdev(values):

    if len(values) < 2:
        return 0.0

    return statistics.pstdev(values)


def timestamp_string(timestamp):

    return datetime.fromtimestamp(
        timestamp,
        timezone.utc
    ).strftime("%Y-%m-%d %H:%M:%S")


# ============================================================
# 3. EXPORT CSV
# ============================================================

def write_csv(filename, rows):

    if not rows:

        print(f"Aucune donnée : {filename}")
        return

    with open(
        filename,
        "w",
        newline="",
        encoding="utf-8"
    ) as file:

        writer = csv.DictWriter(
            file,
            fieldnames=list(rows[0].keys())
        )

        writer.writeheader()
        writer.writerows(rows)

    print(f"CSV créé : {filename}")


# ============================================================
# 4. CONNEXION DERIV
# ============================================================

def get_candles():

    print("Connexion à Deriv...")

    ws = create_connection(
        DERIV_WS,
        timeout=30
    )

    try:

        request = {

            "ticks_history": SYMBOL,

            # PARAMETRE CORRIGE
            "adjust_start_time": 1,

            "count": CANDLE_COUNT,

            "end": "latest",

            "style": "candles",

            "granularity": GRANULARITY
        }

        ws.send(json.dumps(request))

        deadline = time.time() + 30

        while time.time() < deadline:

            response = json.loads(ws.recv())

            if response.get("error"):

                error = response["error"]

                raise Exception(
                    error.get(
                        "message",
                        "Erreur Deriv"
                    )
                )

            if "candles" in response:

                candles = []

                for item in response["candles"]:

                    o = float(item["open"])
                    h = float(item["high"])
                    l = float(item["low"])
                    c = float(item["close"])

                    if h < l:
                        continue

                    candles.append({

                        "epoch": int(item["epoch"]),

                        "open": o,
                        "high": h,
                        "low": l,
                        "close": c

                    })

                candles.sort(
                    key=lambda x: x["epoch"]
                )

                unique = {}

                for candle in candles:

                    unique[candle["epoch"]] = candle

                candles = list(unique.values())

                if len(candles) < BASELINE_CANDLES + 3:

                    raise Exception(
                        "Historique insuffisant."
                    )

                print(
                    "Bougies reçues :",
                    len(candles)
                )

                return candles

        raise TimeoutError(
            "Aucune réponse reçue de Deriv."
        )

    finally:

        ws.close()


# ============================================================
# 5. MICROSCOPIE D'UNE BOUGIE
# ============================================================

def microscope(candle, previous_close=None):

    o = candle["open"]
    h = candle["high"]
    l = candle["low"]
    c = candle["close"]

    # Amplitude
    amplitude = max(0.0, h - l)

    # Corps
    body_signed = c - o
    body = abs(body_signed)

    # Mèches
    upper_wick = max(
        0.0,
        h - max(o, c)
    )

    lower_wick = max(
        0.0,
        min(o, c) - l
    )

    total_wicks = upper_wick + lower_wick

    # Direction
    if c > o:

        direction = "GREEN"

    elif c < o:

        direction = "RED"

    else:

        direction = "DOJI"

    # Saut depuis la clôture précédente
    gap = 0.0

    if previous_close is not None:

        gap = o - previous_close

    return {

        "direction": direction,

        "open": o,
        "high": h,
        "low": l,
        "close": c,

        "amplitude": amplitude,

        "body": body,

        "body_signed": body_signed,

        "upper_wick": upper_wick,

        "lower_wick": lower_wick,

        "total_wicks": total_wicks,

        "body_pct": safe_div(
            body,
            amplitude
        ) * 100,

        "upper_wick_pct": safe_div(
            upper_wick,
            amplitude
        ) * 100,

        "lower_wick_pct": safe_div(
            lower_wick,
            amplitude
        ) * 100,

        "close_position_pct": safe_div(
            c - l,
            amplitude
        ) * 100,

        "wick_balance": (
            upper_wick - lower_wick
        ),

        "body_to_wicks": safe_div(
            body,
            total_wicks
        ),

        "range_body_ratio": safe_div(
            amplitude,
            body
        ),

        "gap": gap,

        "price_change_pct": percentage(
            c - o,
            o
        )

    }


# ============================================================
# 6. ANALYSE MECANIQUE DES DEUX BOUGIES
# ============================================================

def analyze_pair(candle2, candle1):

    a = microscope(candle2)

    b = microscope(
        candle1,
        previous_close=candle2["close"]
    )

    r2 = a["amplitude"]
    r1 = b["amplitude"]

    body2 = a["body"]
    body1 = b["body"]

    close2 = candle2["close"]
    close1 = candle1["close"]

    high2 = candle2["high"]
    high1 = candle1["high"]

    low2 = candle2["low"]
    low1 = candle1["low"]

    # --------------------------------------------------------
    # AMPLITUDE
    # --------------------------------------------------------

    amplitude_change = percentage(
        r1,
        r2
    )

    body_change = percentage(
        body1,
        body2
    )

    # --------------------------------------------------------
    # DEPLACEMENT
    # --------------------------------------------------------

    displacement = close1 - close2

    # --------------------------------------------------------
    # VITESSE ET ACCELERATION
    # --------------------------------------------------------

    speed2 = candle2["close"] - candle2["open"]

    speed1 = candle1["close"] - candle1["open"]

    acceleration = speed1 - speed2

    speed_change = percentage(
        abs(speed1),
        abs(speed2)
    )

    # --------------------------------------------------------
    # VOLATILITE
    # --------------------------------------------------------

    volatility = stdev([
        r2,
        r1
    ])

    average_range = mean([
        r2,
        r1
    ])

    volatility_pct = safe_div(
        volatility,
        average_range
    ) * 100

    # --------------------------------------------------------
    # COMPRESSION ET EXPANSION
    # --------------------------------------------------------

    compression = r1 < r2

    expansion = r1 > r2

    compression_pct = max(
        0.0,
        percentage(r2 - r1, r2)
    )

    expansion_pct = max(
        0.0,
        percentage(r1 - r2, r2)
    )

    # --------------------------------------------------------
    # SAUTS DE PRIX
    # --------------------------------------------------------

    gap = candle1["open"] - candle2["close"]

    high_break = max(
        0.0,
        high1 - high2
    )

    low_break = max(
        0.0,
        low2 - low1
    )

    # --------------------------------------------------------
    # CHEVAUCHEMENT
    # --------------------------------------------------------

    overlap = max(
        0.0,
        min(high1, high2) - max(low1, low2)
    )

    overlap_pct = safe_div(
        overlap,
        min(r1, r2)
    ) * 100

    # --------------------------------------------------------
    # DISTANCE ENTRE LES EXTREMES
    # --------------------------------------------------------

    high_distance = high1 - high2

    low_distance = low1 - low2

    # --------------------------------------------------------
    # VARIATION DES MECHES
    # --------------------------------------------------------

    wick_change = (
        b["total_wicks"] -
        a["total_wicks"]
    )

    upper_wick_change = (
        b["upper_wick"] -
        a["upper_wick"]
    )

    lower_wick_change = (
        b["lower_wick"] -
        a["lower_wick"]
    )

    # --------------------------------------------------------
    # PRESSION
    # --------------------------------------------------------

    bullish_pressure = (
        max(0, speed2) +
        max(0, speed1)
    )

    bearish_pressure = (
        abs(min(0, speed2)) +
        abs(min(0, speed1))
    )

    pressure_balance = (
        bullish_pressure -
        bearish_pressure
    )

    # --------------------------------------------------------
    # SIGNATURE
    # --------------------------------------------------------

    signature = (
        f"{a['direction']}_{b['direction']}"
    )

    if compression:

        signature += "_COMPRESSION"

    elif expansion:

        signature += "_EXPANSION"

    else:

        signature += "_STABLE"

    return {

        "direction_m2": a["direction"],
        "direction_m1": b["direction"],

        "signature": signature,

        # BOUGIE -2
        "m2_open": a["open"],
        "m2_high": a["high"],
        "m2_low": a["low"],
        "m2_close": a["close"],

        "m2_amplitude": r2,
        "m2_body": body2,

        "m2_upper_wick": a["upper_wick"],
        "m2_lower_wick": a["lower_wick"],

        "m2_body_pct": a["body_pct"],

        "m2_upper_wick_pct": a["upper_wick_pct"],

        "m2_lower_wick_pct": a["lower_wick_pct"],

        "m2_close_position_pct": a["close_position_pct"],

        # BOUGIE -1
        "m1_open": b["open"],
        "m1_high": b["high"],
        "m1_low": b["low"],
        "m1_close": b["close"],

        "m1_amplitude": r1,
        "m1_body": body1,

        "m1_upper_wick": b["upper_wick"],
        "m1_lower_wick": b["lower_wick"],

        "m1_body_pct": b["body_pct"],

        "m1_upper_wick_pct": b["upper_wick_pct"],

        "m1_lower_wick_pct": b["lower_wick_pct"],

        "m1_close_position_pct": b["close_position_pct"],

        # AMPLITUDE
        "amplitude_change_pct": amplitude_change,

        "body_change_pct": body_change,

        # COMPRESSION
        "compression": compression,

        "expansion": expansion,

        "compression_pct": compression_pct,

        "expansion_pct": expansion_pct,

        # VITESSE
        "speed_m2": speed2,

        "speed_m1": speed1,

        "speed_change_pct": speed_change,

        "acceleration": acceleration,

        "displacement": displacement,

        # VOLATILITE
        "volatility": volatility,

        "volatility_pct": volatility_pct,

        "average_range": average_range,

        # SAUTS
        "gap": gap,

        "high_break": high_break,

        "low_break": low_break,

        # DISTANCES
        "high_distance": high_distance,

        "low_distance": low_distance,

        "overlap": overlap,

        "overlap_pct": overlap_pct,

        # MECHES
        "wick_change": wick_change,

        "upper_wick_change": upper_wick_change,

        "lower_wick_change": lower_wick_change,

        # PRESSION
        "bullish_pressure": bullish_pressure,

        "bearish_pressure": bearish_pressure,

        "pressure_balance": pressure_balance

    }


# ============================================================
# 7. DETECTION DES SPIKES
# ============================================================

def detect_spike(candles, index):

    current = candles[index]

    # Spike vert uniquement
    if current["close"] <= current["open"]:

        return False

    previous_ranges = []

    start = max(
        0,
        index - BASELINE_CANDLES
    )

    for j in range(start, index):

        amplitude = (
            candles[j]["high"] -
            candles[j]["low"]
        )

        if amplitude > 0:

            previous_ranges.append(amplitude)

    if len(previous_ranges) < MIN_BASELINE:

        return False

    threshold = (
        median(previous_ranges) *
        SPIKE_MULTIPLIER
    )

    current_amplitude = (
        current["high"] -
        current["low"]
    )

    return current_amplitude >= threshold


# ============================================================
# 8. CONSTRUCTION DES ANALYSES
# ============================================================

def build_analysis(candles):

    microscopic = []

    comparisons = []

    for i in range(BASELINE_CANDLES, len(candles)):

        # Les deux bougies précédant la candidate
        candle2 = candles[i - 2]

        candle1 = candles[i - 1]

        candidate = candles[i]

        pair = analyze_pair(
            candle2,
            candle1
        )

        is_spike = detect_spike(
            candles,
            i
        )

        candidate_range = (
            candidate["high"] -
            candidate["low"]
        )

        candidate_body = abs(
            candidate["close"] -
            candidate["open"]
        )

        row = {

            "spike_time": timestamp_string(
                candidate["epoch"]
            ),

            "candle_m2_time": timestamp_string(
                candle2["epoch"]
            ),

            "candle_m1_time": timestamp_string(
                candle1["epoch"]
            ),

            "result": (
                "SPIKE" if is_spike
                else "NO_SPIKE"
            ),

            **pair,

            "outcome_amplitude": candidate_range,

            "outcome_body": candidate_body

        }

        microscopic.append(row)

        comparisons.append({

            "spike_time": row["spike_time"],

            "signature": pair["signature"],

            "result": row["result"],

            "m2_amplitude": pair["m2_amplitude"],

            "m1_amplitude": pair["m1_amplitude"],

            "amplitude_change_pct": (
                pair["amplitude_change_pct"]
            ),

            "volatility": pair["volatility"],

            "compression": pair["compression"],

            "expansion": pair["expansion"],

            "acceleration": pair["acceleration"],

            "displacement": pair["displacement"]

        })

    return microscopic, comparisons


# ============================================================
# 9. STATISTIQUES DES SCENARIOS
# ============================================================

def build_scenario_statistics(rows):

    groups = {}

    for row in rows:

        signature = row["signature"]

        if signature not in groups:

            groups[signature] = {

                "total": 0,

                "spikes": 0,

                "no_spikes": 0,

                "spike_amplitudes": []

            }

        group = groups[signature]

        group["total"] += 1

        if row["result"] == "SPIKE":

            group["spikes"] += 1

            group["spike_amplitudes"].append(
                row["outcome_amplitude"]
            )

        else:

            group["no_spikes"] += 1

    output = []

    for signature, group in groups.items():

        total = group["total"]

        spikes = group["spikes"]

        output.append({

            "scenario": signature,

            "total_occurrences": total,

            "spikes": spikes,

            "no_spikes": group["no_spikes"],

            "spike_frequency_pct": (
                spikes / total * 100
                if total else 0
            ),

            "average_spike_amplitude": mean(
                group["spike_amplitudes"]
            ),

            "median_spike_amplitude": median(
                group["spike_amplitudes"]
            )

        })

    output.sort(
        key=lambda x: x["spike_frequency_pct"],
        reverse=True
    )

    return output


# ============================================================
# 10. STATISTIQUES GENERALES
# ============================================================

def build_general_statistics(rows):

    spikes = [

        row for row in rows

        if row["result"] == "SPIKE"

    ]

    no_spikes = [

        row for row in rows

        if row["result"] == "NO_SPIKE"

    ]

    def average_for(group, key):

        return mean([
            row[key] for row in group
        ])

    metrics = [

        "m2_amplitude",
        "m1_amplitude",

        "amplitude_change_pct",

        "m2_body",
        "m1_body",

        "volatility",
        "volatility_pct",

        "acceleration",
        "displacement",

        "gap",

        "overlap_pct",

        "pressure_balance"

    ]

    output = []

    for metric in metrics:

        spike_average = average_for(
            spikes,
            metric
        )

        normal_average = average_for(
            no_spikes,
            metric
        )

        output.append({

            "metric": metric,

            "average_before_spike": spike_average,

            "average_without_spike": normal_average,

            "difference": (
                spike_average -
                normal_average
            )

        })

    output.append({

        "metric": "TOTAL_CANDIDATES",

        "average_before_spike": len(spikes),

        "average_without_spike": len(no_spikes),

        "difference": len(rows)

    })

    return output


# ============================================================
# 11. TELEGRAM
# ============================================================

def send_telegram(message):

    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:

        print("Telegram non configuré.")

        return

    url = (
        "https://api.telegram.org/"
        f"bot{TELEGRAM_TOKEN}/sendMessage"
    )

    data = urllib.parse.urlencode({

        "chat_id": TELEGRAM_CHAT_ID,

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

            print(
                "Telegram :",
                response.status
            )

    except Exception as error:

        print(
            "Erreur Telegram :",
            error
        )


# ============================================================
# 12. RAPPORT TELEGRAM
# ============================================================

def create_report(rows):

    total = len(rows)

    spikes = sum(

        1 for row in rows

        if row["result"] == "SPIKE"

    )

    no_spikes = total - spikes

    last = rows[-1]

    message = (

        "🔬 BOOM1000 - MICROSCOPIE M1\n\n"

        f"📊 Bougies candidates : {total}\n"

        f"🚀 Spikes détectés : {spikes}\n"

        f"⚪ Sans spike : {no_spikes}\n\n"

        "🔍 DERNIERE PAIRE ANALYSEE\n\n"

        f"Signature : {last['signature']}\n"

        f"Résultat : {last['result']}\n\n"

        "BOUGIE -2\n"

        f"Amplitude : {last['m2_amplitude']:.6f}\n"

        f"Corps : {last['m2_body']:.6f}\n"

        f"Mèche haute : {last['m2_upper_wick']:.6f}\n"

        f"Mèche basse : {last['m2_lower_wick']:.6f}\n\n"

        "BOUGIE -1\n"

        f"Amplitude : {last['m1_amplitude']:.6f}\n"

        f"Corps : {last['m1_body']:.6f}\n"

        f"Mèche haute : {last['m1_upper_wick']:.6f}\n"

        f"Mèche basse : {last['m1_lower_wick']:.6f}\n\n"

        "⚙️ MECANIQUE\n"

        f"Variation amplitude : "
        f"{last['amplitude_change_pct']:.2f}%\n"

        f"Compression : {last['compression']}\n"

        f"Expansion : {last['expansion']}\n"

        f"Volatilité : {last['volatility']:.6f}\n"

        f"Accélération : {last['acceleration']:.6f}\n"

        f"Déplacement : {last['displacement']:.6f}\n"

        f"Saut : {last['gap']:.6f}\n"

        f"Chevauchement : {last['overlap_pct']:.2f}%\n\n"

        "📁 4 fichiers CSV créés."

    )

    return message


# ============================================================
# 13. EXECUTION PRINCIPALE
# ============================================================

def main():

    print("=" * 55)

    print("BOOM1000 - MICROSCOPIE DES 2 BOUGIES")

    print("=" * 55)

    # Récupération des données
    candles = get_candles()

    # Analyse mécanique
    microscopic, comparisons = build_analysis(
        candles
    )

    # Statistiques
    scenarios = build_scenario_statistics(
        microscopic
    )

    general_stats = build_general_statistics(
        microscopic
    )

    # Export CSV
    write_csv(
        CSV_MICRO,
        microscopic
    )

    write_csv(
        CSV_COMPARE,
        comparisons
    )

    write_csv(
        CSV_SCENARIOS,
        scenarios
    )

    write_csv(
        CSV_STATS,
        general_stats
    )

    # Telegram
    report = create_report(
        microscopic
    )

    send_telegram(report)

    # Affichage des meilleurs scénarios
    print("\nTOP 10 SCENARIOS")

    for scenario in scenarios[:10]:

        print(

            scenario["scenario"],

            "| Occurrences :",

            scenario["total_occurrences"],

            "| Spikes :",

            scenario["spikes"],

            "| Fréquence :",

            round(
                scenario["spike_frequency_pct"],
                2
            ),

            "%"

        )

    print("\nAnalyse terminée.")


# ============================================================
# 14. DEMARRAGE
# ============================================================

if __name__ == "__main__":

    try:

        main()

    except Exception as error:

        print(
            "ERREUR :",
            str(error)
        )

        send_telegram(

            "⚠️ BOOM1000 - ERREUR\n\n"
            + str(error)

        )

        raise