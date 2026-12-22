#!/usr/bin/env python3
# ============================================================
# BOOM1000 - ANALYSE RSI AVANT SPIKE
# M1 - EXACTEMENT 2 BOUGIES AVANT LE SPIKE
# RSI 1, 2, 3, 4, 5
# TEST AUTOMATIQUE DES SEUILS 10 A 90
# ============================================================

import os
import json
import logging
from pathlib import Path
from datetime import datetime, timezone
from urllib.request import Request, urlopen
from urllib.parse import urlencode

import numpy as np
import pandas as pd


# ============================================================
# CONFIGURATION
# ============================================================

BASE = Path(__file__).resolve().parent

DATA = BASE / "data"

CANDLE_FILE = DATA / "boom1000_candles.csv"

OUT = DATA / "analyse_rsi"

PERIODS = [1, 2, 3, 4, 5]

THRESHOLDS = range(10, 91)

SPIKE_MULTIPLIER = 3.0
SPIKE_WINDOW = 30
MIN_BASELINE = 10

MIN_OCCURRENCES = 20

TRAIN_RATIO = 0.70

TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

OUT.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


# ============================================================
# CHARGEMENT
# ============================================================

def load_data():

    if not CANDLE_FILE.exists():
        raise FileNotFoundError(
            f"Fichier introuvable : {CANDLE_FILE}"
        )

    raw = pd.read_csv(CANDLE_FILE)

    required = ["epoch", "open", "high", "low", "close"]

    for col in required:
        if col not in raw.columns:
            raise ValueError(
                f"Colonne manquante : {col}"
            )

    df = raw[required].copy()

    for col in required:
        df[col] = pd.to_numeric(
            df[col], errors="coerce"
        )

    df = df.dropna()

    df["epoch"] = df["epoch"].astype("int64")

    df = (
        df.sort_values("epoch")
        .drop_duplicates("epoch", keep="last")
        .reset_index(drop=True)
    )

    df = df[
        (df["high"] >= df["low"]) &
        (df["high"] >= df[["open", "close"]].max(axis=1)) &
        (df["low"] <= df[["open", "close"]].min(axis=1))
    ].reset_index(drop=True)

    if len(df) < 100:
        raise ValueError("Historique insuffisant.")

    return df


# ============================================================
# CALCUL RSI - WILDER
# ============================================================

def calculate_rsi(close, period):

    delta = close.diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period
    ).mean()

    avg_loss = loss.ewm(
        alpha=1 / period,
        adjust=False,
        min_periods=period
    ).mean()

    rs = avg_gain / avg_loss.replace(0, np.nan)

    rsi = 100 - (100 / (1 + rs))

    # Cas particuliers
    rsi = rsi.mask(
        (avg_gain > 0) & (avg_loss == 0),
        100
    )

    rsi = rsi.mask(
        (avg_gain == 0) & (avg_loss > 0),
        0
    )

    rsi = rsi.mask(
        (avg_gain == 0) & (avg_loss == 0),
        50
    )

    return rsi


# ============================================================
# DETECTION DES SPIKES
# ============================================================

def detect_spikes(df):

    x = df.copy()

    x["range"] = x["high"] - x["low"]

    x["median_previous_range"] = (
        x["range"]
        .shift(1)
        .rolling(
            SPIKE_WINDOW,
            min_periods=MIN_BASELINE
        )
        .median()
    )

    x["spike_ratio"] = (
        x["range"] /
        x["median_previous_range"].replace(0, np.nan)
    )

    x["is_spike"] = (
        (x["close"] > x["open"]) &
        (x["spike_ratio"] >= SPIKE_MULTIPLIER) &
        x["median_previous_range"].notna()
    )

    return x


# ============================================================
# PREPARATION DES 2 BOUGIES
# ============================================================

def prepare_pairs(df):

    records = []

    for i in range(2, len(df)):

        candle_2 = df.iloc[i - 2]
        candle_1 = df.iloc[i - 1]
        outcome = df.iloc[i]

        record = {
            "epoch": int(outcome["epoch"]),
            "time_utc": datetime.fromtimestamp(
                int(outcome["epoch"]),
                timezone.utc
            ).strftime("%Y-%m-%d %H:%M:%S"),

            "target_spike": int(outcome["is_spike"]),

            "candle_2_epoch": int(candle_2["epoch"]),
            "candle_1_epoch": int(candle_1["epoch"]),
        }

        for period in PERIODS:

            record[f"rsi{period}_candle2"] = (
                candle_2[f"rsi{period}"]
            )

            record[f"rsi{period}_candle1"] = (
                candle_1[f"rsi{period}"]
            )

        records.append(record)

    return pd.DataFrame(records)


# ============================================================
# STATISTIQUES
# ============================================================

def calculate_stats(frame):

    n = len(frame)

    if n == 0:
        return {
            "N": 0,
            "spikes": 0,
            "rate": 0.0
        }

    spikes = int(frame["target_spike"].sum())

    return {
        "N": n,
        "spikes": spikes,
        "rate": round(spikes / n * 100, 4)
    }


# ============================================================
# TEST DES COMBINAISONS
# ============================================================

def run_tests(pairs):

    results = []

    total = len(pairs)

    split = int(total * TRAIN_RATIO)

    train = pairs.iloc[:split]
    test = pairs.iloc[split:]

    global_stats = calculate_stats(pairs)

    train_global = calculate_stats(train)
    test_global = calculate_stats(test)

    for period in PERIODS:

        for threshold in THRESHOLDS:

            for operator in ["<=", ">="]:

                for mode in [
                    "CANDLE_2",
                    "CANDLE_1",
                    "BOTH"
                ]:

                    col2 = f"rsi{period}_candle2"
                    col1 = f"rsi{period}_candle1"

                    if operator == "<=":

                        condition2 = pairs[col2] <= threshold
                        condition1 = pairs[col1] <= threshold

                    else:

                        condition2 = pairs[col2] >= threshold
                        condition1 = pairs[col1] >= threshold

                    if mode == "CANDLE_2":
                        mask = condition2

                    elif mode == "CANDLE_1":
                        mask = condition1

                    else:
                        mask = condition2 & condition1

                    selected = pairs[mask].copy()

                    selected_train = train[
                        mask.reindex(
                            train.index,
                            fill_value=False
                        )
                    ]

                    selected_test = test[
                        mask.reindex(
                            test.index,
                            fill_value=False
                        )
                    ]

                    historical = calculate_stats(selected)
                    training = calculate_stats(selected_train)
                    validation = calculate_stats(selected_test)

                    if historical["N"] < MIN_OCCURRENCES:
                        continue

                    lift = (
                        historical["rate"] /
                        global_stats["rate"]
                        if global_stats["rate"] > 0
                        else 0
                    )

                    results.append({

                        "rsi_period": period,

                        "threshold": threshold,

                        "operator": operator,

                        "mode": mode,

                        "N_total": historical["N"],

                        "spikes_total": historical["spikes"],

                        "rate_total": historical["rate"],

                        "lift_global": round(lift, 3),

                        "N_train": training["N"],

                        "spikes_train": training["spikes"],

                        "rate_train": training["rate"],

                        "N_validation": validation["N"],

                        "spikes_validation": validation["spikes"],

                        "rate_validation": validation["rate"],

                        "global_rate": global_stats["rate"],

                        "global_train": train_global["rate"],

                        "global_validation": test_global["rate"]

                    })

    result = pd.DataFrame(results)

    if not result.empty:

        result = result.sort_values(
            [
                "rate_validation",
                "N_validation",
                "rate_train"
            ],
            ascending=[False, False, False]
        )

    return result


# ============================================================
# TELEGRAM
# ============================================================

def telegram(message):

    if not TOKEN or not CHAT_ID:
        return

    try:

        url = (
            f"https://api.telegram.org/bot{TOKEN}/sendMessage"
        )

        data = urlencode({

            "chat_id": CHAT_ID,

            "text": message,

            "disable_web_page_preview": "true"

        }).encode()

        request = Request(url, data=data)

        with urlopen(request, timeout=20) as response:
            response.read()

    except Exception as exc:

        logging.warning(
            "Telegram erreur : %s",
            exc
        )


# ============================================================
# RAPPORT
# ============================================================

def create_report(results, pairs):

    global_stats = calculate_stats(pairs)

    lines = []

    lines.append("BOOM1000 - ANALYSE RSI AVANT SPIKE")
    lines.append("=" * 45)

    lines.append(
        f"Date : {datetime.now(timezone.utc)}"
    )

    lines.append(
        f"Nombre de configurations : {len(results)}"
    )

    lines.append(
        f"Nombre de paires : {len(pairs)}"
    )

    lines.append(
        f"Nombre de spikes : {global_stats['spikes']}"
    )

    lines.append(
        f"Taux global : {global_stats['rate']}%"
    )

    lines.append("")

    lines.append("TOP 20 CONFIGURATIONS")

    lines.append("-" * 45)

    if results.empty:

        lines.append(
            "Aucune configuration avec suffisamment de répétitions."
        )

    else:

        for _, row in results.head(20).iterrows():

            lines.append(

                f"RSI({int(row['rsi_period'])}) "
                f"{row['mode']} "
                f"{row['operator']} {int(row['threshold'])} | "

                f"N={int(row['N_total'])} | "

                f"Spikes={int(row['spikes_total'])} | "

                f"Historique={row['rate_total']}% | "

                f"Train={row['rate_train']}% | "

                f"Validation={row['rate_validation']}% | "

                f"N validation={int(row['N_validation'])}"

            )

    lines.append("")
    lines.append(
        "IMPORTANT : les résultats sont statistiques, "
        "pas des garanties de prédiction."
    )

    return "\n".join(lines)


# ============================================================
# EXECUTION
# ============================================================

def main():

    logging.info("Chargement BOOM1000 M1...")

    df = load_data()

    logging.info("Calcul des RSI 1 à 5...")

    for period in PERIODS:

        df[f"rsi{period}"] = calculate_rsi(
            df["close"],
            period
        )

    logging.info("Détection des spikes...")

    df = detect_spikes(df)

    logging.info("Construction des paires de 2 bougies...")

    pairs = prepare_pairs(df)

    # Exclure les lignes sans RSI disponible.
    rsi_columns = [
        f"rsi{p}_candle{c}"
        for p in PERIODS
        for c in [1, 2]
    ]

    pairs = pairs.dropna(
        subset=rsi_columns
    ).reset_index(drop=True)

    logging.info(
        "Paires disponibles : %s",
        len(pairs)
    )

    logging.info("Test automatique des seuils...")

    results = run_tests(pairs)

    # Sauvegarde des données.
    pairs.to_csv(
        OUT / "rsi_2bougies_detail.csv",
        index=False
    )

    results.to_csv(
        OUT / "rsi_resultats_complets.csv",
        index=False
    )

    report = create_report(
        results,
        pairs
    )

    (OUT / "rapport_rsi.txt").write_text(
        report,
        encoding="utf-8"
    )

    metadata = {

        "symbol": "BOOM1000",

        "timeframe": "M1",

        "candles_before_spike": 2,

        "rsi_periods": PERIODS,

        "thresholds": list(THRESHOLDS),

        "total_pairs": len(pairs),

        "total_spikes": int(
            pairs["target_spike"].sum()
        ),

        "configurations_tested": len(results),

        "generated_utc": datetime.now(
            timezone.utc
        ).isoformat()

    }

    (OUT / "metadata_rsi.json").write_text(
        json.dumps(
            metadata,
            indent=2
        ),
        encoding="utf-8"
    )

    print(report)

    telegram(report[:3900])

    logging.info("Analyse RSI terminée.")


if __name__ == "__main__":
    main()