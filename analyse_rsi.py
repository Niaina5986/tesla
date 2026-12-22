import os
import glob
import json
import urllib.request
import urllib.parse
from datetime import datetime, timezone

import numpy as np
import pandas as pd


# ============================================================
# BOOM1000 - ANALYSE AVANT SPIKE
# V1 CONSERVEE + V2 A V7
# ============================================================

CANDLE_FILE = "data/boom1000_candles.csv"
TICK_FILES = "data/ticks/*.csv"

OUTPUT_DIR = "results"
os.makedirs(OUTPUT_DIR, exist_ok=True)

SPIKE_MULTIPLIER = 3.0
SPIKE_WINDOW = 30
MIN_BASELINE = 10

TRAIN_RATIO = 0.70

MIN_TOTAL_N = 100
MIN_VALIDATION_N = 30

# V1 INTENABLE
V1_RSI = 89
V1_CLOSE_POSITION = 0.80


# ============================================================
# RSI
# ============================================================

def calculate_rsi(series, period):

    delta = series.diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()

    avg_loss = loss.ewm(
        alpha=1 / period,
        min_periods=period,
        adjust=False
    ).mean()

    rs = avg_gain / avg_loss.replace(0, np.nan)

    rsi = 100 - (100 / (1 + rs))

    rsi = rsi.mask(
        (avg_loss == 0) & (avg_gain > 0), 100
    )

    rsi = rsi.mask(
        (avg_gain == 0) & (avg_loss > 0), 0
    )

    return rsi


# ============================================================
# LECTURE DES BOUGIES
# ============================================================

def load_candles():

    df = pd.read_csv(CANDLE_FILE)

    required = [
        "epoch",
        "open",
        "high",
        "low",
        "close"
    ]

    for col in required:
        if col not in df.columns:
            raise ValueError(
                f"Colonne manquante : {col}"
            )

    df = df.drop_duplicates("epoch")

    df = df.sort_values("epoch").reset_index(drop=True)

    for col in ["open", "high", "low", "close"]:
        df[col] = pd.to_numeric(
            df[col], errors="coerce"
        )

    df = df.dropna(
        subset=["open", "high", "low", "close"]
    )

    return df.reset_index(drop=True)


# ============================================================
# LECTURE DES TICKS
# ============================================================

def load_ticks():

    files = glob.glob(TICK_FILES)

    if not files:
        print("ATTENTION : aucun fichier tick trouvé.")
        return None

    frames = []

    for file in files:

        try:

            tick = pd.read_csv(file)

            required = [
                "epoch",
                "price"
            ]

            if not all(c in tick.columns for c in required):
                continue

            tick = tick[required].copy()

            tick["epoch"] = pd.to_numeric(
                tick["epoch"], errors="coerce"
            )

            tick["price"] = pd.to_numeric(
                tick["price"], errors="coerce"
            )

            tick = tick.dropna()

            frames.append(tick)

        except Exception as e:
            print("Erreur tick :", file, e)

    if not frames:
        return None

    ticks = pd.concat(
        frames,
        ignore_index=True
    )

    ticks = ticks.drop_duplicates("epoch")

    ticks = ticks.sort_values("epoch")

    ticks["minute"] = (
        ticks["epoch"] // 60
    ).astype(int)

    ticks["movement"] = (
        ticks["price"].diff().abs()
    )

    return ticks


# ============================================================
# SPIKES
# ============================================================

def detect_spikes(df):

    ranges = df["high"] - df["low"]

    previous_baseline = (
        ranges.shift(1)
        .rolling(
            SPIKE_WINDOW,
            min_periods=MIN_BASELINE
        )
        .median()
    )

    threshold = (
        previous_baseline * SPIKE_MULTIPLIER
    )

    green = df["close"] > df["open"]

    spike = (
        (ranges >= threshold)
        & green
        & threshold.notna()
    )

    return spike.fillna(False)


# ============================================================
# MICROSTRUCTURE DES DEUX BOUGIES
# ============================================================

def calculate_features(df, ticks):

    data = df.copy()

    candle_range = (
        data["high"] - data["low"]
    ).replace(0, np.nan)

    data["close_position"] = (
        (data["close"] - data["low"])
        / candle_range
    )

    data["upper_wick_ratio"] = (
        data["high"]
        - data[["open", "close"]].max(axis=1)
    ) / candle_range

    data["lower_wick_ratio"] = (
        data[["open", "close"]].min(axis=1)
        - data["low"]
    ) / candle_range

    data["volatility"] = candle_range

    data["volatility_ratio"] = (
        candle_range
        / candle_range.shift(1).rolling(
            30,
            min_periods=10
        ).median()
    )

    # RSI
    for period in range(1, 6):

        data[f"rsi_{period}"] = calculate_rsi(
            data["close"],
            period
        )

    # ========================================================
    # TICKS PAR MINUTE
    # ========================================================

    if ticks is not None:

        tick_stats = ticks.groupby("minute").agg(
            tick_count=("price", "count"),
            tick_movement=("movement", "sum"),
            tick_range=("price", lambda x: x.max() - x.min())
        )

        tick_stats.index.name = "minute"

        data["minute"] = (
            data["epoch"] // 60
        ).astype(int)

        data = data.merge(
            tick_stats,
            left_on="minute",
            right_index=True,
            how="left"
        )

        data["tick_count"] = (
            data["tick_count"].fillna(0)
        )

        data["tick_movement"] = (
            data["tick_movement"].fillna(0)
        )

        data["tick_range"] = (
            data["tick_range"].fillna(0)
        )

        data["tick_activity_ratio"] = (
            data["tick_count"]
            / data["tick_count"].shift(1).rolling(
                30,
                min_periods=10
            ).median()
        )

        data["tick_movement_ratio"] = (
            data["tick_movement"]
            / data["tick_movement"].shift(1).rolling(
                30,
                min_periods=10
            ).median()
        )

    else:

        for col in [
            "tick_count",
            "tick_movement",
            "tick_range",
            "tick_activity_ratio",
            "tick_movement_ratio"
        ]:
            data[col] = np.nan

    # ========================================================
    # DISTANCE DEPUIS LE DERNIER SPIKE
    # ========================================================

    data["spike"] = detect_spikes(data)

    distance = []
    last_spike = None

    for i in range(len(data)):

        if last_spike is None:
            distance.append(np.nan)
        else:
            distance.append(i - last_spike)

        if data.loc[i, "spike"]:
            last_spike = i

    data["minutes_since_spike"] = distance

    return data


# ============================================================
# DATASET : EXACTEMENT C2 ET C1
# ============================================================

def build_dataset(data):

    rows = []

    for i in range(2, len(data)):

        c2 = data.iloc[i - 2]
        c1 = data.iloc[i - 1]
        target = data.iloc[i]

        row = {
            "epoch": target["epoch"],
            "spike": int(target["spike"]),

            # V1
            "c1_rsi4": c1["rsi_4"],
            "c1_rsi5": c1["rsi_5"],
            "c1_close_position": c1["close_position"],

            # RSI C2
            "c2_rsi4": c2["rsi_4"],
            "c2_rsi5": c2["rsi_5"],

            # MECHES
            "c1_upper_wick": c1["upper_wick_ratio"],
            "c1_lower_wick": c1["lower_wick_ratio"],

            "c2_upper_wick": c2["upper_wick_ratio"],
            "c2_lower_wick": c2["lower_wick_ratio"],

            # VOLATILITE
            "c1_volatility_ratio": c1["volatility_ratio"],
            "c2_volatility_ratio": c2["volatility_ratio"],

            # TICKS
            "c1_tick_count": c1["tick_count"],
            "c2_tick_count": c2["tick_count"],

            "c1_tick_activity": c1["tick_activity_ratio"],
            "c2_tick_activity": c2["tick_activity_ratio"],

            "c1_tick_movement": c1["tick_movement_ratio"],
            "c2_tick_movement": c2["tick_movement_ratio"],

            # TEMPS DEPUIS LE DERNIER SPIKE
            "minutes_since_spike": c1["minutes_since_spike"]
        }

        rows.append(row)

    result = pd.DataFrame(rows)

    return result


# ============================================================
# EVALUATION
# ============================================================

def evaluate(df, name, mask):

    selected = df.loc[mask]

    n = len(selected)

    if n < MIN_TOTAL_N:
        return None

    split = int(len(df) * TRAIN_RATIO)

    train = selected[selected.index < split]
    validation = selected[selected.index >= split]

    if len(validation) < MIN_VALIDATION_N:
        return None

    total_spikes = int(selected["spike"].sum())

    train_rate = (
        train["spike"].mean() * 100
        if len(train) else 0
    )

    validation_rate = (
        validation["spike"].mean() * 100
    )

    historical_rate = (
        total_spikes / n * 100
    )

    return {
        "strategie": name,
        "N": n,
        "spikes": total_spikes,
        "historique": historical_rate,
        "train": train_rate,
        "validation": validation_rate,
        "N_validation": len(validation)
    }


# ============================================================
# CONDITIONS
# ============================================================

def run_analysis(dataset):

    results = []

    valid = dataset.dropna(
        subset=[
            "c1_rsi4",
            "c1_close_position"
        ]
    ).copy()

    # ========================================================
    # V1 - NE JAMAIS SUPPRIMER
    # ========================================================

    v1 = (
        (valid["c1_rsi4"] >= V1_RSI)
        &
        (
            valid["c1_close_position"]
            >= V1_CLOSE_POSITION
        )
    )

    result = evaluate(
        valid,
        "V1 - RSI4>=89 + close_position>=0.8",
        v1
    )

    if result:
        results.append(result)

    # ========================================================
    # V2 - CONFIRMATION RSI5
    # ========================================================

    for threshold in [80, 85, 87, 89, 90, 92, 95]:

        mask = (
            v1
            & (valid["c1_rsi5"] >= threshold)
        )

        result = evaluate(
            valid,
            f"V2 - V1 + RSI5>={threshold}",
            mask
        )

        if result:
            results.append(result)

    # ========================================================
    # V3 - ACTIVITE DES TICKS
    # ========================================================

    for threshold in [0.5, 0.7, 1.0, 1.2, 1.5, 2.0]:

        mask = (
            v1
            & (
                valid["c1_tick_activity"]
                >= threshold
            )
        )

        result = evaluate(
            valid,
            f"V3 - V1 + tick_activity>={threshold}",
            mask
        )

        if result:
            results.append(result)

    # ========================================================
    # V4 - VOLATILITE
    # ========================================================

    for threshold in [0.5, 0.7, 0.9, 1.0, 1.2, 1.5, 2.0]:

        mask = (
            v1
            & (
                valid["c1_volatility_ratio"]
                >= threshold
            )
        )

        result = evaluate(
            valid,
            f"V4 - V1 + volatility>={threshold}",
            mask
        )

        if result:
            results.append(result)

    # ========================================================
    # V5 - MECHES
    # ========================================================

    for feature in [
        "c1_upper_wick",
        "c1_lower_wick",
        "c2_upper_wick",
        "c2_lower_wick"
    ]:

        for threshold in [
            0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7
        ]:

            mask = (
                v1
                & (valid[feature] >= threshold)
            )

            result = evaluate(
                valid,
                f"V5 - V1 + {feature}>={threshold}",
                mask
            )

            if result:
                results.append(result)

    # ========================================================
    # V6 - TEMPS DEPUIS LE DERNIER SPIKE
    # ========================================================

    for minimum in [5, 10, 15, 20, 30, 40, 50, 60]:

        mask = (
            v1
            & (
                valid["minutes_since_spike"]
                >= minimum
            )
        )

        result = evaluate(
            valid,
            f"V6 - V1 + minutes_since_spike>={minimum}",
            mask
        )

        if result:
            results.append(result)

    # ========================================================
    # V7 - COMBINAISONS
    # ========================================================

    combinations = [
        (
            "RSI5>=87 + tick_activity>=1",
            valid["c1_rsi5"] >= 87,
            valid["c1_tick_activity"] >= 1
        ),
        (
            "RSI5>=87 + volatility>=1",
            valid["c1_rsi5"] >= 87,
            valid["c1_volatility_ratio"] >= 1
        ),
        (
            "tick_activity>=1 + volatility>=1",
            valid["c1_tick_activity"] >= 1,
            valid["c1_volatility_ratio"] >= 1
        ),
        (
            "upper_wick>=0.3 + lower_wick>=0.3",
            valid["c1_upper_wick"] >= 0.3,
            valid["c1_lower_wick"] >= 0.3
        )
    ]

    for name, condition1, condition2 in combinations:

        mask = v1 & condition1 & condition2

        result = evaluate(
            valid,
            "V7 - V1 + " + name,
            mask
        )

        if result:
            results.append(result)

    return results


# ============================================================
# TELEGRAM
# ============================================================

def send_telegram(message):

    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    if not token or not chat_id:
        print("Telegram non configuré.")
        return

    url = (
        f"https://api.telegram.org/bot{token}/sendMessage"
    )

    data = urllib.parse.urlencode({
        "chat_id": chat_id,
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


# ============================================================
# MAIN
# ============================================================

def main():

    print("=" * 60)
    print("BOOM1000 - ANALYSE AVANT SPIKE")
    print("=" * 60)

    candles = load_candles()

    ticks = load_ticks()

    data = calculate_features(
        candles,
        ticks
    )

    dataset = build_dataset(data)

    dataset.to_csv(
        f"{OUTPUT_DIR}/dataset_detail.csv",
        index=False
    )

    results = run_analysis(dataset)

    ranking = pd.DataFrame(results)

    if ranking.empty:

        print("Aucune configuration suffisamment documentée.")
        return

    ranking = ranking.sort_values(
        ["validation", "N_validation", "N"],
        ascending=[False, False, False]
    )

    ranking.to_csv(
        f"{OUTPUT_DIR}/classement_complet.csv",
        index=False
    )

    print("\nTOP 30 CONFIGURATIONS")

    print(
        ranking.head(30).to_string(index=False)
    )

    # ========================================================
    # RAPPORT
    # ========================================================

    total = len(dataset)

    spikes = int(dataset["spike"].sum())

    global_rate = (
        spikes / total * 100
        if total else 0
    )

    report = []

    report.append(
        "BOOM1000 - ANALYSE COMBINEE RSI + MICRO"
    )

    report.append("=" * 50)

    report.append(
        f"Date : {datetime.now(timezone.utc)}"
    )

    report.append(
        f"Nombre de paires : {total}"
    )

    report.append(
        f"Nombre de spikes : {spikes}"
    )

    report.append(
        f"Taux global : {global_rate:.4f}%"
    )

    report.append(
        f"Configurations retenues : {len(ranking)}"
    )

    report.append("\nTOP 30 CONFIGURATIONS")

    report.append(
        ranking.head(30).to_string(index=False)
    )

    report_text = "\n".join(report)

    with open(
        f"{OUTPUT_DIR}/rapport.txt",
        "w",
        encoding="utf-8"
    ) as f:

        f.write(report_text)

    with open(
        f"{OUTPUT_DIR}/metadata.json",
        "w",
        encoding="utf-8"
    ) as f:

        json.dump({
            "version": "V1_TO_V7",
            "global_rate": global_rate,
            "total": total,
            "spikes": spikes,
            "date": datetime.now(
                timezone.utc
            ).isoformat()
        }, f, indent=4)

    print("\nAnalyse terminée.")

    send_telegram(
        report_text[:4000]
    )


if __name__ == "__main__":
    main()