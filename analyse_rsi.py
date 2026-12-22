import os
import json
import itertools
import requests
import numpy as np
import pandas as pd

from datetime import datetime, timezone

# =====================================================
# CONFIGURATION
# =====================================================

INPUT_FILE = "data/boom1000_candles.csv"
OUTPUT_DIR = "data/analyse_combinee"

RSI_PERIODS = [1, 2, 3, 4, 5]
RSI_THRESHOLDS = range(10, 91)

SPIKE_MULTIPLIER = 3.0
SPIKE_WINDOW = 30
MIN_BASELINE = 10

MIN_VALIDATION_N = 100
MIN_TOTAL_N = 200

TRAIN_RATIO = 0.70

os.makedirs(OUTPUT_DIR, exist_ok=True)

# =====================================================
# TELEGRAM
# =====================================================

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")


def telegram(message):

    if not BOT_TOKEN or not CHAT_ID:
        return

    try:
        requests.post(
            f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage",
            json={
                "chat_id": CHAT_ID,
                "text": message[:4000]
            },
            timeout=20
        )

    except Exception as e:
        print("Telegram error:", e)


# =====================================================
# CHARGEMENT
# =====================================================

def load_data():

    if not os.path.exists(INPUT_FILE):
        raise FileNotFoundError(INPUT_FILE)

    df = pd.read_csv(INPUT_FILE)

    df.columns = [
        str(c).strip().lower()
        for c in df.columns
    ]

    aliases = {
        "open": ["open", "o"],
        "high": ["high", "h"],
        "low": ["low", "l"],
        "close": ["close", "c"],
        "time": ["time", "timestamp", "epoch", "date"]
    }

    rename = {}

    for target, possibilities in aliases.items():

        for col in possibilities:

            if col in df.columns:
                rename[col] = target
                break

    df = df.rename(columns=rename)

    required = ["open", "high", "low", "close"]

    for col in required:

        if col not in df.columns:
            raise ValueError(
                f"Colonne manquante: {col}"
            )

    for col in required:
        df[col] = pd.to_numeric(
            df[col],
            errors="coerce"
        )

    df = df.dropna(
        subset=required
    ).reset_index(drop=True)

    if "time" in df.columns:

        if pd.api.types.is_numeric_dtype(df["time"]):

            median_time = df["time"].median()

            unit = "ms" if median_time > 1e11 else "s"

            df["time"] = pd.to_datetime(
                df["time"],
                unit=unit,
                utc=True,
                errors="coerce"
            )

        else:

            df["time"] = pd.to_datetime(
                df["time"],
                utc=True,
                errors="coerce"
            )

    else:

        df["time"] = np.arange(len(df))

    df = df.sort_values(
        "time"
    ).reset_index(drop=True)

    return df


# =====================================================
# RSI WILDER
# =====================================================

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

    rsi = rsi.mask(
        (avg_loss == 0) & (avg_gain > 0),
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


# =====================================================
# SPIKE DETECTION
# =====================================================

def detect_spikes(df):

    candle_range = (
        df["high"] - df["low"]
    )

    previous_median = candle_range.shift(1).rolling(
        SPIKE_WINDOW,
        min_periods=MIN_BASELINE
    ).median()

    spike = (
        candle_range >=
        previous_median * SPIKE_MULTIPLIER
    )

    return spike.fillna(False)


# =====================================================
# MICROSCOPIC FEATURES
# =====================================================

def candle_features(row, prefix):

    o = row["open"]
    h = row["high"]
    l = row["low"]
    c = row["close"]

    total_range = max(h - l, 0)

    body = abs(c - o)

    upper_wick = h - max(o, c)
    lower_wick = min(o, c) - l

    if total_range > 0:

        body_ratio = body / total_range

        upper_ratio = upper_wick / total_range

        lower_ratio = lower_wick / total_range

        close_position = (
            (c - l) / total_range
        )

    else:

        body_ratio = 0
        upper_ratio = 0
        lower_ratio = 0
        close_position = 0.5

    return {

        f"{prefix}_range": total_range,

        f"{prefix}_body": body,

        f"{prefix}_upper_wick": upper_wick,

        f"{prefix}_lower_wick": lower_wick,

        f"{prefix}_body_ratio": body_ratio,

        f"{prefix}_upper_ratio": upper_ratio,

        f"{prefix}_lower_ratio": lower_ratio,

        f"{prefix}_close_position": close_position,

        f"{prefix}_bullish": int(c > o),

        f"{prefix}_bearish": int(c < o),

        f"{prefix}_doji": int(
            body_ratio <= 0.10
        ),

        f"{prefix}_body_wick_ratio": (
            body / (upper_wick + lower_wick + 1e-12)
        )
    }


# =====================================================
# FEATURES DE VOLATILITE
# =====================================================

def volatility_features(df, index):

    results = {}

    # Exclusivement les deux bougies précédentes

    candle2 = df.iloc[index - 2]
    candle1 = df.iloc[index - 1]

    range2 = candle2["high"] - candle2["low"]
    range1 = candle1["high"] - candle1["low"]

    results["range_difference"] = range1 - range2

    results["range_ratio"] = (
        range1 / (range2 + 1e-12)
    )

    results["range_sum"] = range1 + range2

    results["body_difference"] = (
        abs(candle1["close"] - candle1["open"])
        -
        abs(candle2["close"] - candle2["open"])
    )

    results["same_direction"] = int(
        (candle1["close"] > candle1["open"])
        ==
        (candle2["close"] > candle2["open"])
    )

    results["two_bullish"] = int(
        candle1["close"] > candle1["open"]
        and candle2["close"] > candle2["open"]
    )

    results["two_bearish"] = int(
        candle1["close"] < candle1["open"]
        and candle2["close"] < candle2["open"]
    )

    results["price_change"] = (
        candle1["close"] - candle2["open"]
    )

    return results


# =====================================================
# CONSTRUCTION DATASET
# =====================================================

def build_dataset(df):

    df["spike"] = detect_spikes(df)

    for period in RSI_PERIODS:

        df[f"rsi_{period}"] = calculate_rsi(
            df["close"],
            period
        )

    records = []

    for i in range(2, len(df)):

        c2 = df.iloc[i - 2]
        c1 = df.iloc[i - 1]
        target = df.iloc[i]

        if pd.isna(c2["rsi_1"]) or pd.isna(c1["rsi_1"]):
            continue

        record = {

            "time": target["time"],

            "spike": int(target["spike"]),

        }

        record.update(
            candle_features(c2, "c2")
        )

        record.update(
            candle_features(c1, "c1")
        )

        record.update(
            volatility_features(df, i)
        )

        for period in RSI_PERIODS:

            record[f"rsi_{period}_c2"] = c2[
                f"rsi_{period}"
            ]

            record[f"rsi_{period}_c1"] = c1[
                f"rsi_{period}"
            ]

            record[f"rsi_{period}_difference"] = (
                c1[f"rsi_{period}"]
                -
                c2[f"rsi_{period}"]
            )

        records.append(record)

    result = pd.DataFrame(records)

    result = result.replace(
        [np.inf, -np.inf],
        np.nan
    ).dropna().reset_index(drop=True)

    return result


# =====================================================
# CONDITIONS RSI
# =====================================================

def generate_rsi_conditions():

    conditions = []

    for period in RSI_PERIODS:

        for candle in ["c2", "c1"]:

            column = f"rsi_{period}_{candle}"

            for threshold in RSI_THRESHOLDS:

                conditions.append({

                    "name": (
                        f"RSI({period}) {candle} <= {threshold}"
                    ),

                    "column": column,

                    "operator": "<=",

                    "threshold": threshold

                })

                conditions.append({

                    "name": (
                        f"RSI({period}) {candle} >= {threshold}"
                    ),

                    "column": column,

                    "operator": ">=",

                    "threshold": threshold

                })

    return conditions


# =====================================================
# CONDITIONS MICROSCOPIQUES
# =====================================================

def generate_micro_conditions():

    conditions = []

    definitions = {

        "c1_body_ratio": [
            0.10, 0.20, 0.30, 0.40,
            0.50, 0.60, 0.70, 0.80
        ],

        "c2_body_ratio": [
            0.10, 0.20, 0.30, 0.40,
            0.50, 0.60, 0.70, 0.80
        ],

        "c1_upper_ratio": [
            0.10, 0.20, 0.30, 0.40, 0.50
        ],

        "c1_lower_ratio": [
            0.10, 0.20, 0.30, 0.40, 0.50
        ],

        "c2_upper_ratio": [
            0.10, 0.20, 0.30, 0.40, 0.50
        ],

        "c2_lower_ratio": [
            0.10, 0.20, 0.30, 0.40, 0.50
        ],

        "c1_close_position": [
            0.10, 0.20, 0.30, 0.40,
            0.50, 0.60, 0.70, 0.80, 0.90
        ],

        "c2_close_position": [
            0.10, 0.20, 0.30, 0.40,
            0.50, 0.60, 0.70, 0.80, 0.90
        ]
    }

    for column, thresholds in definitions.items():

        for threshold in thresholds:

            conditions.append({

                "name": f"{column} <= {threshold}",

                "column": column,

                "operator": "<=",

                "threshold": threshold

            })

            conditions.append({

                "name": f"{column} >= {threshold}",

                "column": column,

                "operator": ">=",

                "threshold": threshold

            })

    return conditions


# =====================================================
# EVALUATION
# =====================================================

def evaluate_condition(df, conditions):

    mask = pd.Series(
        True,
        index=df.index
    )

    for condition in conditions:

        column = condition["column"]

        threshold = condition["threshold"]

        if condition["operator"] == "<=":

            mask &= df[column] <= threshold

        else:

            mask &= df[column] >= threshold

    selected = df.loc[mask]

    n = len(selected)

    spikes = int(selected["spike"].sum())

    rate = (
        spikes / n * 100
        if n else 0
    )

    return mask, n, spikes, rate


def wilson_lower(successes, total, z=1.96):

    if total == 0:
        return 0

    p = successes / total

    denominator = 1 + z * z / total

    center = p + z * z / (2 * total)

    margin = z * np.sqrt(
        p * (1 - p) / total
        +
        z * z / (4 * total * total)
    )

    return max(
        0,
        (center - margin) / denominator
    ) * 100


# =====================================================
# ANALYSE COMBINEE
# =====================================================

def run_analysis(df):

    split = int(
        len(df) * TRAIN_RATIO
    )

    train = df.iloc[:split]

    validation = df.iloc[split:]

    conditions = (
        generate_rsi_conditions()
        +
        generate_micro_conditions()
    )

    results = []

    seen = set()

    # 1. RSI seul

    for condition in generate_rsi_conditions():

        mask, n, spikes, rate = evaluate_condition(
            df,
            [condition]
        )

        if n < MIN_TOTAL_N:
            continue

        train_selected = train.loc[
            mask.iloc[:len(train)].values
        ]

        validation_selected = validation.loc[
            mask.iloc[len(train):].values
        ]

        vn = len(validation_selected)

        vs = int(
            validation_selected["spike"].sum()
        )

        if vn < MIN_VALIDATION_N:
            continue

        train_rate = (
            train_selected["spike"].mean() * 100
            if len(train_selected) else 0
        )

        validation_rate = (
            vs / vn * 100
        )

        signature = (
            tuple(mask.values)
        )

        if signature in seen:
            continue

        seen.add(signature)

        results.append({

            "configuration": condition["name"],

            "type": "RSI",

            "N": n,

            "spikes": spikes,

            "historique": rate,

            "train": train_rate,

            "validation": validation_rate,

            "N_validation": vn,

            "spikes_validation": vs,

            "wilson_validation": wilson_lower(vs, vn)

        })

    # 2. Combinaisons RSI + microstructure

    rsi_conditions = generate_rsi_conditions()

    micro_conditions = generate_micro_conditions()

    for rsi_condition, micro_condition in itertools.product(
        rsi_conditions,
        micro_conditions
    ):

        combined = [
            rsi_condition,
            micro_condition
        ]

        mask, n, spikes, rate = evaluate_condition(
            df,
            combined
        )

        if n < MIN_TOTAL_N:
            continue

        train_mask = mask.iloc[:len(train)].values

        validation_mask = mask.iloc[len(train):].values

        train_selected = train.loc[train_mask]

        validation_selected = validation.loc[
            validation_mask
        ]

        vn = len(validation_selected)

        vs = int(
            validation_selected["spike"].sum()
        )

        if vn < MIN_VALIDATION_N:
            continue

        train_rate = (
            train_selected["spike"].mean() * 100
            if len(train_selected) else 0
        )

        validation_rate = (
            vs / vn * 100
        )

        signature = tuple(mask.values)

        if signature in seen:
            continue

        seen.add(signature)

        results.append({

            "configuration": (
                rsi_condition["name"]
                +
                " + "
                +
                micro_condition["name"]
            ),

            "type": "RSI + MICRO",

            "N": n,

            "spikes": spikes,

            "historique": rate,

            "train": train_rate,

            "validation": validation_rate,

            "N_validation": vn,

            "spikes_validation": vs,

            "wilson_validation": wilson_lower(vs, vn)

        })

    result_df = pd.DataFrame(results)

    if result_df.empty:
        return result_df

    result_df = result_df.sort_values(
        by=[
            "wilson_validation",
            "validation",
            "N_validation",
            "N"
        ],
        ascending=False
    )

    return result_df.reset_index(drop=True)


# =====================================================
# SAUVEGARDE
# =====================================================

def save_results(df, results):

    df.to_csv(
        f"{OUTPUT_DIR}/dataset_detail.csv",
        index=False
    )

    results.to_csv(
        f"{OUTPUT_DIR}/classement_complet.csv",
        index=False
    )

    if results.empty:
        return

    results.head(100).to_csv(
        f"{OUTPUT_DIR}/top100.csv",
        index=False
    )


# =====================================================
# RAPPORT
# =====================================================

def create_report(df, results):

    total = len(df)

    spikes = int(
        df["spike"].sum()
    )

    global_rate = (
        spikes / total * 100
        if total else 0
    )

    lines = [

        "BOOM1000 - ANALYSE COMBINEE RSI + MICRO",

        "=" * 55,

        f"Date : {datetime.now(timezone.utc)}",

        f"Nombre de paires : {total}",

        f"Nombre de spikes : {spikes}",

        f"Taux global : {global_rate:.4f}%",

        f"Configurations retenues : {len(results)}",

        "",

        "TOP 30 CONFIGURATIONS",

        "-" * 55

    ]

    if results.empty:

        lines.append(
            "Aucune configuration ne respecte les critères."
        )

    else:

        for _, row in results.head(30).iterrows():

            lines.append(

                f"{row['configuration']} | "

                f"N={row['N']} | "

                f"Spikes={row['spikes']} | "

                f"Historique={row['historique']:.2f}% | "

                f"Train={row['train']:.2f}% | "

                f"Validation={row['validation']:.2f}% | "

                f"N validation={row['N_validation']} | "

                f"Wilson={row['wilson_validation']:.2f}%"

            )

    lines.extend([

        "",

        "IMPORTANT : résultats statistiques, pas des garanties."

    ])

    return "\n".join(lines)


# =====================================================
# MAIN
# =====================================================

def main():

    print("Chargement des données...")

    df = load_data()

    print("Construction des caractéristiques...")

    dataset = build_dataset(df)

    print("Analyse RSI + microstructure...")

    results = run_analysis(dataset)

    save_results(
        dataset,
        results
    )

    report = create_report(
        dataset,
        results
    )

    print(report)

    with open(
        f"{OUTPUT_DIR}/rapport.txt",
        "w",
        encoding="utf-8"
    ) as file:

        file.write(report)

    metadata = {

        "date": datetime.now(
            timezone.utc
        ).isoformat(),

        "candles": len(df),

        "pairs": len(dataset),

        "spikes": int(
            dataset["spike"].sum()
        ),

        "configurations": len(results)

    }

    with open(
        f"{OUTPUT_DIR}/metadata.json",
        "w"
    ) as file:

        json.dump(
            metadata,
            file,
            indent=4
        )

    telegram(report)

    print("\nAnalyse terminée.")


if __name__ == "__main__":

    main()