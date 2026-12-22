#!/usr/bin/env python3
# ============================================================
# BOOM1000 - MICROANALYSE M1 DES 2 BOUGIES AVANT SPIKE
# Deriv Public WebSocket + CSV + Telegram
# Lecture seule : aucun ordre de trading.
# ============================================================

import os
import csv
import json
import time
import math
import statistics
import logging
import urllib.parse
import urllib.request

from pathlib import Path
from datetime import datetime, timezone

from websocket import create_connection


# ============================================================
# CONFIGURATION
# ============================================================

SYMBOL = os.getenv("DERIV_SYMBOL", "BOOM1000")

CANDLE_COUNT = 2000
GRANULARITY = 60

WS_URL = "wss://api.derivws.com/trading/v1/options/ws/public"

# Détection statistique du spike
BASELINE_CANDLES = 30
SPIKE_MULTIPLIER = 3.0

# Dossier de sortie
BASE_DIR = Path(__file__).resolve().parent

# NOMS EXACTS ATTENDUS PAR GITHUB ACTIONS
CANDLES_FILE = BASE_DIR / "boom1000_candles.csv"
SPIKES_FILE = BASE_DIR / "boom1000_spikes.csv"
STATISTICS_FILE = BASE_DIR / "boom1000_statistics.csv"

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


# ============================================================
# UTILITAIRES
# ============================================================

def safe_div(a, b):
    if b is None or b == 0:
        return 0.0
    return a / b


def safe_float(value, default=0.0):
    try:
        result = float(value)
        if math.isfinite(result):
            return result
    except (TypeError, ValueError):
        pass
    return default


def average(values):
    values = [v for v in values if math.isfinite(v)]
    return statistics.mean(values) if values else 0.0


def median(values):
    values = [v for v in values if math.isfinite(v)]
    return statistics.median(values) if values else 0.0


def pct_change(current, previous):
    if previous == 0:
        return 0.0
    return ((current - previous) / previous) * 100.0


def candle_time(epoch):
    return datetime.fromtimestamp(
        epoch, timezone.utc
    ).strftime("%Y-%m-%d %H:%M:%S")


# ============================================================
# CONNEXION DERIV
# ============================================================

def connect_deriv():

    logging.info("Connexion à Deriv...")

    ws = create_connection(
        WS_URL,
        timeout=30,
        enable_multithread=True,
        origin="https://app.deriv.com"
    )

    logging.info("Connexion Deriv établie.")

    return ws


def request_candles(ws):

    payload = {
        "ticks_history": SYMBOL,
        "adjust_start_time": 1,
        "count": CANDLE_COUNT,
        "end": "latest",
        "style": "candles",
        "granularity": GRANULARITY
    }

    ws.send(json.dumps(payload))

    deadline = time.time() + 60

    while time.time() < deadline:

        raw = ws.recv()
        data = json.loads(raw)

        if "error" in data:
            error = data["error"]
            raise RuntimeError(
                "Erreur Deriv : "
                + str(error.get("code"))
                + " - "
                + str(error.get("message"))
            )

        if "candles" not in data:
            continue

        candles = []

        for item in data["candles"]:

            candle = {
                "epoch": int(item["epoch"]),
                "open": safe_float(item["open"]),
                "high": safe_float(item["high"]),
                "low": safe_float(item["low"]),
                "close": safe_float(item["close"])
            }

            if candle["high"] < candle["low"]:
                continue

            candles.append(candle)

        candles.sort(key=lambda x: x["epoch"])

        # Éliminer la bougie M1 en cours de formation.
        current_minute = int(time.time() // 60) * 60

        candles = [
            c for c in candles
            if c["epoch"] < current_minute
        ]

        if not candles:
            raise RuntimeError("Aucune bougie M1 clôturée reçue.")

        # Éliminer les doublons
        unique = {}

        for candle in candles:
            unique[candle["epoch"]] = candle

        candles = list(unique.values())
        candles.sort(key=lambda x: x["epoch"])

        logging.info(
            "%s bougies M1 récupérées.",
            len(candles)
        )

        return candles

    raise TimeoutError("Délai dépassé pendant la récupération des bougies.")


# ============================================================
# ANALYSE D'UNE BOUGIE
# ============================================================

def analyze_single_candle(candle):

    o = candle["open"]
    h = candle["high"]
    l = candle["low"]
    c = candle["close"]

    amplitude = max(0.0, h - l)
    body_signed = c - o
    body = abs(body_signed)

    upper_wick = max(0.0, h - max(o, c))
    lower_wick = max(0.0, min(o, c) - l)

    if body_signed > 0:
        direction = "GREEN"
    elif body_signed < 0:
        direction = "RED"
    else:
        direction = "DOJI"

    return {
        "epoch": candle["epoch"],
        "datetime_utc": candle_time(candle["epoch"]),

        "open": o,
        "high": h,
        "low": l,
        "close": c,

        "direction": direction,

        "amplitude": amplitude,
        "body": body,
        "body_signed": body_signed,

        "upper_wick": upper_wick,
        "lower_wick": lower_wick,

        "body_pct": safe_div(body, amplitude) * 100,
        "upper_wick_pct": safe_div(upper_wick, amplitude) * 100,
        "lower_wick_pct": safe_div(lower_wick, amplitude) * 100,

        "close_position": safe_div(c - l, amplitude),

        "upper_wick_body_ratio": safe_div(upper_wick, body),
        "lower_wick_body_ratio": safe_div(lower_wick, body),

        "wick_total": upper_wick + lower_wick,

        "body_to_range": safe_div(body, amplitude)
    }


# ============================================================
# ANALYSE MICROSCOPIQUE DES 2 BOUGIES
# ============================================================

def analyze_pair(candle_2, candle_1, outcome):

    a = analyze_single_candle(candle_2)
    b = analyze_single_candle(candle_1)

    r2 = a["amplitude"]
    r1 = b["amplitude"]

    body2 = a["body"]
    body1 = b["body"]

    displacement = b["close"] - a["close"]

    jump = b["open"] - a["close"]

    speed_2 = a["body_signed"]
    speed_1 = b["body_signed"]

    acceleration = speed_1 - speed_2

    volatility = statistics.pstdev([r2, r1])

    amplitude_change = pct_change(r1, r2)

    body_change = pct_change(body1, body2)

    if r1 > r2:
        expansion = True
        compression = False
        mechanical_state = "EXPANSION"

    elif r1 < r2:
        expansion = False
        compression = True
        mechanical_state = "COMPRESSION"

    else:
        expansion = False
        compression = False
        mechanical_state = "STABLE"

    overlap = max(
        0.0,
        min(a["high"], b["high"]) -
        max(a["low"], b["low"])
    )

    overlap_pct = safe_div(
        overlap,
        min(r2, r1)
    ) * 100

    high_break = b["high"] > a["high"]
    low_break = b["low"] < a["low"]

    close_above_previous_high = b["close"] > a["high"]
    close_below_previous_low = b["close"] < a["low"]

    wick_change = (
        b["wick_total"] - a["wick_total"]
    )

    bullish_pressure = (
        a["lower_wick"] + b["lower_wick"]
    )

    bearish_pressure = (
        a["upper_wick"] + b["upper_wick"]
    )

    direction_signature = (
        a["direction"] + "_" + b["direction"]
    )

    signature = (
        direction_signature + "_" + mechanical_state
    )

    return {

        "datetime_candle_minus_2": a["datetime_utc"],
        "datetime_candle_minus_1": b["datetime_utc"],

        "outcome": outcome,

        # Direction
        "direction_minus_2": a["direction"],
        "direction_minus_1": b["direction"],
        "signature": signature,

        # OHLC bougie -2
        "open_minus_2": a["open"],
        "high_minus_2": a["high"],
        "low_minus_2": a["low"],
        "close_minus_2": a["close"],

        # OHLC bougie -1
        "open_minus_1": b["open"],
        "high_minus_1": b["high"],
        "low_minus_1": b["low"],
        "close_minus_1": b["close"],

        # Amplitudes
        "amplitude_minus_2": r2,
        "amplitude_minus_1": r1,
        "amplitude_change_pct": amplitude_change,

        # Corps
        "body_minus_2": body2,
        "body_minus_1": body1,
        "body_change_pct": body_change,

        "body_signed_minus_2": speed_2,
        "body_signed_minus_1": speed_1,

        # Mèches
        "upper_wick_minus_2": a["upper_wick"],
        "upper_wick_minus_1": b["upper_wick"],

        "lower_wick_minus_2": a["lower_wick"],
        "lower_wick_minus_1": b["lower_wick"],

        "upper_wick_pct_minus_2": a["upper_wick_pct"],
        "upper_wick_pct_minus_1": b["upper_wick_pct"],

        "lower_wick_pct_minus_2": a["lower_wick_pct"],
        "lower_wick_pct_minus_1": b["lower_wick_pct"],

        "body_pct_minus_2": a["body_pct"],
        "body_pct_minus_1": b["body_pct"],

        "wick_total_minus_2": a["wick_total"],
        "wick_total_minus_1": b["wick_total"],

        # Volatilité et vitesse
        "volatility_2_candles": volatility,

        "speed_minus_2": speed_2,
        "speed_minus_1": speed_1,

        "acceleration_proxy": acceleration,

        "displacement": displacement,
        "jump": jump,

        # Compression / expansion
        "expansion": expansion,
        "compression": compression,
        "mechanical_state": mechanical_state,

        # Chevauchement
        "overlap": overlap,
        "overlap_pct": overlap_pct,

        # Cassures
        "high_break": high_break,
        "low_break": low_break,

        "close_above_previous_high": close_above_previous_high,
        "close_below_previous_low": close_below_previous_low,

        # Pression
        "wick_change": wick_change,
        "bullish_pressure": bullish_pressure,
        "bearish_pressure": bearish_pressure,

        "pressure_difference": (
            bullish_pressure - bearish_pressure
        )
    }


# ============================================================
# DÉTECTION DES SPIKES
# ============================================================

def detect_spike(candles, index):

    current = analyze_single_candle(candles[index])

    if current["direction"] != "GREEN":
        return False, 0.0

    previous_ranges = []

    start = max(0, index - BASELINE_CANDLES)

    for j in range(start, index):

        previous = analyze_single_candle(candles[j])

        if previous["amplitude"] > 0:
            previous_ranges.append(previous["amplitude"])

    if len(previous_ranges) < 10:
        return False, 0.0

    baseline = median(previous_ranges)

    threshold = baseline * SPIKE_MULTIPLIER

    detected = current["amplitude"] >= threshold

    return detected, threshold


# ============================================================
# ANALYSE COMPLÈTE
# ============================================================

def analyze_all(candles):

    candle_records = []
    spike_records = []
    pair_records = []

    logging.info("Début de l'analyse microscopique.")

    analyzed_candles = [
        analyze_single_candle(c)
        for c in candles
    ]

    for row in analyzed_candles:
        candle_records.append(row)

    for i in range(BASELINE_CANDLES, len(candles)):

        # Les deux bougies AVANT le candidat
        candle_minus_2 = candles[i - 2]
        candle_minus_1 = candles[i - 1]

        detected, threshold = detect_spike(candles, i)

        outcome = "SPIKE" if detected else "NO_SPIKE"

        pair = analyze_pair(
            candle_minus_2,
            candle_minus_1,
            outcome
        )

        pair["candidate_datetime"] = candle_time(
            candles[i]["epoch"]
        )

        pair["candidate_amplitude"] = (
            analyzed_candles[i]["amplitude"]
        )

        pair["candidate_body"] = (
            analyzed_candles[i]["body"]
        )

        pair["spike_threshold"] = threshold

        pair_records.append(pair)

        if detected:

            spike = dict(analyzed_candles[i])

            spike["spike_threshold"] = threshold

            spike["candidate_index"] = i

            spike_records.append(spike)

    logging.info(
        "Bougies : %s | Paires : %s | Spikes : %s",
        len(candle_records),
        len(pair_records),
        len(spike_records)
    )

    return candle_records, spike_records, pair_records


# ============================================================
# STATISTIQUES DES SCÉNARIOS
# ============================================================

def build_statistics(pair_records):

    groups = {}

    for row in pair_records:

        signature = row["signature"]

        if signature not in groups:
            groups[signature] = []

        groups[signature].append(row)

    results = []

    total_pairs = len(pair_records)

    total_spikes = sum(
        1 for r in pair_records
        if r["outcome"] == "SPIKE"
    )

    baseline_rate = safe_div(
        total_spikes,
        total_pairs
    ) * 100

    for signature, rows in groups.items():

        count = len(rows)

        spikes = [
            r for r in rows
            if r["outcome"] == "SPIKE"
        ]

        no_spikes = [
            r for r in rows
            if r["outcome"] == "NO_SPIKE"
        ]

        spike_rate = safe_div(
            len(spikes),
            count
        ) * 100

        results.append({

            "signature": signature,

            "total_occurrences": count,

            "spikes": len(spikes),

            "no_spikes": len(no_spikes),

            "spike_rate_pct": round(spike_rate, 4),

            "overall_baseline_pct": round(
                baseline_rate, 4
            ),

            "difference_vs_baseline_pct": round(
                spike_rate - baseline_rate, 4
            ),

            "average_amplitude_minus_2": average([
                r["amplitude_minus_2"] for r in rows
            ]),

            "average_amplitude_minus_1": average([
                r["amplitude_minus_1"] for r in rows
            ]),

            "average_amplitude_change_pct": average([
                r["amplitude_change_pct"] for r in rows
            ]),

            "average_volatility": average([
                r["volatility_2_candles"] for r in rows
            ]),

            "average_acceleration": average([
                r["acceleration_proxy"] for r in rows
            ]),

            "average_displacement": average([
                r["displacement"] for r in rows
            ]),

            "average_overlap_pct": average([
                r["overlap_pct"] for r in rows
            ]),

            "average_lower_wick_minus_1": average([
                r["lower_wick_minus_1"] for r in rows
            ]),

            "average_upper_wick_minus_1": average([
                r["upper_wick_minus_1"] for r in rows
            ])
        })

    results.sort(
        key=lambda x: (
            x["spike_rate_pct"],
            x["total_occurrences"]
        ),
        reverse=True
    )

    return results, baseline_rate


# ============================================================
# EXPORT CSV
# ============================================================

def write_csv(path, records):

    if not records:
        logging.warning("Aucune donnée pour %s", path.name)
        return

    fieldnames = list(records[0].keys())

    with path.open(
        "w",
        newline="",
        encoding="utf-8-sig"
    ) as f:

        writer = csv.DictWriter(
            f,
            fieldnames=fieldnames,
            extrasaction="ignore"
        )

        writer.writeheader()
        writer.writerows(records)

    logging.info(
        "CSV créé : %s (%s lignes)",
        path.name,
        len(records)
    )


# ============================================================
# TELEGRAM
# ============================================================

def send_telegram(message):

    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:

        logging.warning(
            "Telegram non configuré. "
            "Vérifie TELEGRAM_BOT_TOKEN et TELEGRAM_CHAT_ID."
        )

        return

    url = (
        "https://api.telegram.org/bot"
        + TELEGRAM_TOKEN
        + "/sendMessage"
    )

    payload = urllib.parse.urlencode({

        "chat_id": TELEGRAM_CHAT_ID,

        "text": message,

        "disable_web_page_preview": "true"

    }).encode("utf-8")

    request = urllib.request.Request(
        url,
        data=payload,
        method="POST"
    )

    with urllib.request.urlopen(
        request,
        timeout=30
    ) as response:

        result = json.loads(
            response.read().decode("utf-8")
        )

    if not result.get("ok"):
        raise RuntimeError(
            "Erreur Telegram : " + str(result)
        )

    logging.info("Message Telegram envoyé.")


# ============================================================
# RAPPORT TELEGRAM
# ============================================================

def build_report(
    candles,
    candle_records,
    spike_records,
    pair_records,
    statistics_records,
    baseline_rate
):

    total = len(pair_records)

    no_spike = total - len(spike_records)

    last_pair = pair_records[-1] if pair_records else None

    lines = [

        "🔬 BOOM1000 - MICROSCOPIE M1",

        "",

        f"📊 Bougies analysées : {len(candles)}",

        f"🔍 Paires analysées : {total}",

        f"🚀 Spikes détectés : {len(spike_records)}",

        f"⚪ Sans spike : {no_spike}",

        f"📈 Taux global : {baseline_rate:.2f}%",

        "",

        "🔍 DERNIÈRE PAIRE ANALYSÉE"
    ]

    if last_pair:

        lines += [

            "",

            f"Signature : {last_pair['signature']}",

            f"Résultat : {last_pair['outcome']}",

            "",

            "BOUGIE -2",

            f"Direction : {last_pair['direction_minus_2']}",

            f"Amplitude : {last_pair['amplitude_minus_2']:.6f}",

            f"Corps : {last_pair['body_minus_2']:.6f}",

            f"Mèche haute : {last_pair['upper_wick_minus_2']:.6f}",

            f"Mèche basse : {last_pair['lower_wick_minus_2']:.6f}",

            "",

            "BOUGIE -1",

            f"Direction : {last_pair['direction_minus_1']}",

            f"Amplitude : {last_pair['amplitude_minus_1']:.6f}",

            f"Corps : {last_pair['body_minus_1']:.6f}",

            f"Mèche haute : {last_pair['upper_wick_minus_1']:.6f}",

            f"Mèche basse : {last_pair['lower_wick_minus_1']:.6f}",

            "",

            "⚙️ MÉCANIQUE",

            f"Variation amplitude : {last_pair['amplitude_change_pct']:.2f}%",

            f"Compression : {last_pair['compression']}",

            f"Expansion : {last_pair['expansion']}",

            f"Volatilité : {last_pair['volatility_2_candles']:.6f}",

            f"Accélération : {last_pair['acceleration_proxy']:.6f}",

            f"Déplacement : {last_pair['displacement']:.6f}",

            f"Saut : {last_pair['jump']:.6f}",

            f"Chevauchement : {last_pair['overlap_pct']:.2f}%",

            f"Pression haussière : {last_pair['bullish_pressure']:.6f}",

            f"Pression baissière : {last_pair['bearish_pressure']:.6f}"
        ]

    lines += [

        "",

        "📁 3 fichiers CSV créés.",

        "⚠️ Analyse statistique, pas une prédiction garantie."
    ]

    return "\n".join(lines)


# ============================================================
# MAIN
# ============================================================

def main():

    logging.info("Démarrage BOOM1000 M1.")

    ws = None

    try:

        ws = connect_deriv()

        candles = request_candles(ws)

    finally:

        if ws is not None:
            try:
                ws.close()
            except Exception:
                pass

    if len(candles) <= BASELINE_CANDLES + 2:

        raise RuntimeError(
            "Pas assez de bougies pour effectuer l'analyse."
        )

    (
        candle_records,
        spike_records,
        pair_records
    ) = analyze_all(candles)

    if not pair_records:
        raise RuntimeError("Aucune paire analysable.")

    statistics_records, baseline_rate = build_statistics(
        pair_records
    )

    # Fichiers avec les noms attendus par GitHub Actions.
    write_csv(
        CANDLES_FILE,
        candle_records
    )

    write_csv(
        SPIKES_FILE,
        spike_records
    )

    write_csv(
        STATISTICS_FILE,
        statistics_records
    )

    report = build_report(
        candles,
        candle_records,
        spike_records,
        pair_records,
        statistics_records,
        baseline_rate
    )

    print("\n" + report + "\n")

    send_telegram(report)

    logging.info("Analyse terminée avec succès.")


if __name__ == "__main__":

    try:
        main()

    except Exception as exc:

        logging.exception("Erreur d'exécution.")

        try:
            send_telegram(
                "🚨 ERREUR BOOM1000 M1\n"
                + type(exc).__name__
                + " : "
                + str(exc)
            )
        except Exception:
            pass

        raise