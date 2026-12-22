#!/usr/bin/env python3
# ============================================================
# BOOM1000 — ANALYSE MICROSCOPIQUE M1 + TICKS
# Analyse indépendante du collecteur existant.
# Lecture seule : aucun ordre de trading.
# ============================================================

import os
import json
import glob
import math
import logging
import urllib.parse
import urllib.request
from pathlib import Path
from datetime import datetime, timezone

import numpy as np
import pandas as pd


# ============================================================
# CONFIGURATION
# ============================================================

BASE = Path(__file__).resolve().parent
DATA = BASE / "data"
TICK_DIR = DATA / "ticks"
OUT = DATA / "analyse"

CANDLE_FILE = DATA / "boom1000_candles.csv"

SPIKE_MULTIPLIER = 3.0
SPIKE_WINDOW = 30
MIN_BASELINE = 10

MIN_PATTERN_COUNT = 20

OUT.mkdir(parents=True, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(message)s"
)


# ============================================================
# OUTILS
# ============================================================

def normalize(name):
    return "".join(
        c.lower() for c in str(name)
        if c.isalnum()
    )


def find_col(df, aliases, required=True):
    mapping = {normalize(c): c for c in df.columns}

    for alias in aliases:
        key = normalize(alias)
        if key in mapping:
            return mapping[key]

    if required:
        raise ValueError(
            f"Colonne introuvable : {aliases}. "
            f"Colonnes disponibles : {list(df.columns)}"
        )

    return None


def number(value):
    try:
        result = float(value)
        return result if math.isfinite(result) else np.nan
    except (TypeError, ValueError):
        return np.nan


def safe_div(a, b):
    if pd.isna(a) or pd.isna(b) or b == 0:
        return np.nan
    return a / b


def longest_run(values, target):
    best = 0
    current = 0

    for value in values:
        if value == target:
            current += 1
            best = max(best, current)
        else:
            current = 0

    return best


# ============================================================
# CHARGEMENT DES BOUGIES
# ============================================================

def load_candles():

    if not CANDLE_FILE.exists():
        raise FileNotFoundError(
            f"CSV introuvable : {CANDLE_FILE}"
        )

    raw = pd.read_csv(CANDLE_FILE)

    epoch_col = find_col(
        raw, ["epoch", "timestamp", "time"]
    )

    open_col = find_col(raw, ["open", "o"])
    high_col = find_col(raw, ["high", "h"])
    low_col = find_col(raw, ["low", "l"])
    close_col = find_col(raw, ["close", "c"])

    df = pd.DataFrame()

    df["epoch"] = pd.to_numeric(
        raw[epoch_col], errors="coerce"
    )

    for name, col in [
        ("open", open_col),
        ("high", high_col),
        ("low", low_col),
        ("close", close_col)
    ]:
        df[name] = pd.to_numeric(
            raw[col], errors="coerce"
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
    ].copy()

    df["time_utc"] = pd.to_datetime(
        df["epoch"], unit="s", utc=True
    )

    if len(df) < 100:
        raise ValueError("Historique insuffisant : moins de 100 bougies.")

    return df.reset_index(drop=True)


# ============================================================
# CHARGEMENT DES TICKS
# ============================================================

def load_ticks():

    files = sorted(
        glob.glob(str(TICK_DIR / "boom1000_ticks_*.csv"))
    )

    if not files:
        logging.warning("Aucun fichier mensuel de ticks trouvé.")
        return pd.DataFrame()

    frames = []

    for filename in files:

        try:
            raw = pd.read_csv(filename)

            if raw.empty:
                continue

            epoch_col = find_col(
                raw, ["epoch", "timestamp", "time"]
            )

            price_col = find_col(
                raw, ["price", "quote", "close"]
            )

            frame = pd.DataFrame({
                "epoch": pd.to_numeric(
                    raw[epoch_col], errors="coerce"
                ),
                "price": pd.to_numeric(
                    raw[price_col], errors="coerce"
                )
            })

            frames.append(frame)

        except Exception as exc:
            logging.warning(
                "Fichier ticks ignoré %s : %s",
                filename, exc
            )

    if not frames:
        return pd.DataFrame()

    ticks = pd.concat(frames, ignore_index=True)

    ticks = ticks.dropna()

    ticks["epoch"] = ticks["epoch"].astype("int64")

    ticks = ticks[ticks["price"] > 0]

    # Suppression des doublons exacts d'enregistrement.
    ticks = (
        ticks.sort_values("epoch")
        .drop_duplicates(["epoch", "price"])
        .reset_index(drop=True)
    )

    # Variation entre deux ticks successifs.
    ticks["change"] = ticks["price"].diff()

    ticks["direction"] = np.select(
        [
            ticks["change"] > 0,
            ticks["change"] < 0
        ],
        [1, -1],
        default=0
    )

    ticks["minute_epoch"] = (
        ticks["epoch"] // 60
    ) * 60

    return ticks


# ============================================================
# ANALYSE MICROSCOPIQUE D'UNE BOUGIE
# ============================================================

def candle_features(row, prefix):

    o = float(row["open"])
    h = float(row["high"])
    l = float(row["low"])
    c = float(row["close"])

    amplitude = max(h - l, 0)
    body = abs(c - o)

    upper = max(0, h - max(o, c))
    lower = max(0, min(o, c) - l)

    result = {}

    result[prefix + "_open"] = o
    result[prefix + "_high"] = h
    result[prefix + "_low"] = l
    result[prefix + "_close"] = c

    result[prefix + "_range"] = amplitude
    result[prefix + "_body"] = body

    result[prefix + "_upper_wick"] = upper
    result[prefix + "_lower_wick"] = lower

    result[prefix + "_direction"] = (
        1 if c > o else
        -1 if c < o else 0
    )

    result[prefix + "_body_pct"] = (
        safe_div(body, amplitude) * 100
    )

    result[prefix + "_upper_pct"] = (
        safe_div(upper, amplitude) * 100
    )

    result[prefix + "_lower_pct"] = (
        safe_div(lower, amplitude) * 100
    )

    result[prefix + "_close_position"] = (
        safe_div(c - l, amplitude)
    )

    result[prefix + "_open_position"] = (
        safe_div(o - l, amplitude)
    )

    result[prefix + "_wick_ratio"] = (
        safe_div(upper + lower, body)
    )

    result[prefix + "_upper_lower_ratio"] = (
        safe_div(upper, lower)
    )

    result[prefix + "_body_range_ratio"] = (
        safe_div(body, amplitude)
    )

    result[prefix + "_is_doji"] = int(
        amplitude > 0 and body / amplitude <= 0.10
    )

    result[prefix + "_is_hammer"] = int(
        lower >= body * 2 and upper <= body
        and amplitude > 0
    )

    result[prefix + "_is_shooting_star"] = int(
        upper >= body * 2 and lower <= body
        and amplitude > 0
    )

    result[prefix + "_is_full_body"] = int(
        amplitude > 0 and body / amplitude >= 0.80
    )

    return result


# ============================================================
# ANALYSE MICROSCOPIQUE DES TICKS PAR MINUTE
# ============================================================

def tick_features(ticks):

    if ticks.empty:
        return pd.DataFrame()

    records = []

    for minute, group in ticks.groupby("minute_epoch"):

        group = group.sort_values("epoch")

        prices = group["price"].to_numpy()
        changes = group["change"].to_numpy()
        directions = group["direction"].to_numpy()

        valid_changes = changes[1:]
        valid_changes = valid_changes[
            np.isfinite(valid_changes)
        ]

        up = int((directions == 1).sum())
        down = int((directions == -1).sum())
        flat = int((directions == 0).sum())

        count = len(group)

        first = prices[0]
        last = prices[-1]

        positive = valid_changes[
            valid_changes > 0
        ]

        negative = valid_changes[
            valid_changes < 0
        ]

        abs_changes = np.abs(valid_changes)

        intervals = np.diff(
            group["epoch"].to_numpy()
        )

        intervals = intervals[
            intervals >= 0
        ]

        record = {
            "minute_epoch": int(minute),

            "tick_count": count,

            "tick_up": up,
            "tick_down": down,
            "tick_flat": flat,

            "tick_up_pct": safe_div(up, count) * 100,
            "tick_down_pct": safe_div(down, count) * 100,
            "tick_flat_pct": safe_div(flat, count) * 100,

            "tick_first_price": first,
            "tick_last_price": last,

            "tick_net_change": last - first,

            "tick_min_price": float(np.min(prices)),
            "tick_max_price": float(np.max(prices)),

            "tick_path_range": float(
                np.max(prices) - np.min(prices)
            ),

            "tick_total_absolute_movement": float(
                np.sum(abs_changes)
            ),

            "tick_positive_movement": float(
                np.sum(positive)
            ),

            "tick_negative_movement": float(
                np.sum(negative)
            ),

            "tick_mean_change": (
                float(np.mean(valid_changes))
                if len(valid_changes) else np.nan
            ),

            "tick_mean_abs_change": (
                float(np.mean(abs_changes))
                if len(abs_changes) else np.nan
            ),

            "tick_max_jump": (
                float(np.max(abs_changes))
                if len(abs_changes) else np.nan
            ),

            "tick_min_jump": (
                float(np.min(abs_changes))
                if len(abs_changes) else np.nan
            ),

            "tick_change_std": (
                float(np.std(valid_changes))
                if len(valid_changes) else np.nan
            ),

            "tick_change_median": (
                float(np.median(valid_changes))
                if len(valid_changes) else np.nan
            ),

            "tick_change_p90": (
                float(np.quantile(abs_changes, 0.90))
                if len(abs_changes) else np.nan
            ),

            "tick_longest_up_run": longest_run(
                directions, 1
            ),

            "tick_longest_down_run": longest_run(
                directions, -1
            ),

            "tick_direction_changes": int(
                np.sum(
                    directions[1:] != directions[:-1]
                )
            ),

            "tick_interval_mean": (
                float(np.mean(intervals))
                if len(intervals) else np.nan
            ),

            "tick_interval_median": (
                float(np.median(intervals))
                if len(intervals) else np.nan
            ),

            "tick_interval_min": (
                float(np.min(intervals))
                if len(intervals) else np.nan
            ),

            "tick_interval_max": (
                float(np.max(intervals))
                if len(intervals) else np.nan
            ),

            "tick_per_second": count / 60.0
        }

        # Répartition des ticks en 6 périodes de 10 secondes.
        relative = group["epoch"].to_numpy() - minute

        for start in range(0, 60, 10):

            end = start + 10

            mask = (
                (relative >= start) &
                (relative < end)
            )

            record[
                f"ticks_seconds_{start}_{end}"
            ] = int(mask.sum())

        records.append(record)

    return pd.DataFrame(records)


# ============================================================
# DÉTECTION DES SPIKES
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

    x["is_green"] = x["close"] > x["open"]

    x["is_spike"] = (
        x["is_green"] &
        (x["spike_ratio"] >= SPIKE_MULTIPLIER) &
        x["median_previous_range"].notna()
    )

    return x


# ============================================================
# ANALYSE DES DEUX BOUGIES AVANT CHAQUE MINUTE
# ============================================================

def build_pairs(df, tick_df):

    records = []

    tick_map = {}

    if not tick_df.empty:
        tick_map = {
            int(row["minute_epoch"]): row.to_dict()
            for _, row in tick_df.iterrows()
        }

    for i in range(2, len(df)):

        outcome = df.iloc[i]

        candle_a = df.iloc[i - 2]
        candle_b = df.iloc[i - 1]

        # Les deux bougies prédictives.
        fa = candle_features(candle_a, "candle_2")
        fb = candle_features(candle_b, "candle_1")

        record = {
            "outcome_epoch": int(outcome["epoch"]),
            "outcome_time_utc": str(outcome["time_utc"]),

            "candle_2_epoch": int(candle_a["epoch"]),
            "candle_1_epoch": int(candle_b["epoch"]),

            "target_spike": int(outcome["is_spike"]),

            "target_range": float(outcome["range"]),
            "target_spike_ratio": number(
                outcome["spike_ratio"]
            )
        }

        record.update(fa)
        record.update(fb)

        # Comparaison entre les deux bougies.
        record["pair_range_difference"] = (
            candle_b["high"] - candle_b["low"]
        ) - (
            candle_a["high"] - candle_a["low"]
        )

        record["pair_body_difference"] = (
            abs(candle_b["close"] - candle_b["open"])
            - abs(candle_a["close"] - candle_a["open"])
        )

        record["pair_body_ratio"] = safe_div(
            abs(candle_b["close"] - candle_b["open"]),
            abs(candle_a["close"] - candle_a["open"])
        )

        record["pair_range_ratio"] = safe_div(
            candle_b["high"] - candle_b["low"],
            candle_a["high"] - candle_a["low"]
        )

        record["pair_close_change"] = (
            candle_b["close"] - candle_a["close"]
        )

        record["pair_open_gap"] = (
            candle_b["open"] - candle_a["close"]
        )

        record["pair_overlap"] = max(
            0,
            min(candle_a["high"], candle_b["high"])
            - max(candle_a["low"], candle_b["low"])
        )

        record["pair_overlap_pct"] = safe_div(
            record["pair_overlap"],
            min(
                candle_a["high"] - candle_a["low"],
                candle_b["high"] - candle_b["low"]
            )
        )

        record["pair_high_break"] = int(
            candle_b["high"] > candle_a["high"]
        )

        record["pair_low_break"] = int(
            candle_b["low"] < candle_a["low"]
        )

        record["pair_close_above_previous_high"] = int(
            candle_b["close"] > candle_a["high"]
        )

        record["pair_close_below_previous_low"] = int(
            candle_b["close"] < candle_a["low"]
        )

        # Caractéristiques tick des deux minutes.
        for prefix, candle in [
            ("tick_2", candle_a),
            ("tick_1", candle_b)
        ]:

            minute = (
                int(candle["epoch"]) // 60
            ) * 60

            tick = tick_map.get(minute)

            if tick:

                for key, value in tick.items():

                    if key == "minute_epoch":
                        continue

                    record[
                        prefix + "_" + key
                    ] = value

            else:

                record[prefix + "_tick_count"] = np.nan
                record[prefix + "_tick_up"] = np.nan
                record[prefix + "_tick_down"] = np.nan
                record[prefix + "_tick_flat"] = np.nan

        # Différences d'activité des ticks.
        record["pair_tick_count_difference"] = (
            number(record.get("tick_1_tick_count"))
            - number(record.get("tick_2_tick_count"))
        )

        record["pair_tick_direction_difference"] = (
            number(record.get("tick_1_tick_up"))
            - number(record.get("tick_1_tick_down"))
        )

        records.append(record)

    return pd.DataFrame(records)


# ============================================================
# CATÉGORISATION DES CONFIGURATIONS
# ============================================================

def add_patterns(df):

    x = df.copy()

    def direction(v):
        if pd.isna(v):
            return "NA"
        if v > 0:
            return "VERT"
        if v < 0:
            return "ROUGE"
        return "DOJI"

    def size_class(v):
        if pd.isna(v):
            return "NA"
        if v < 0.25:
            return "TRES_PETIT"
        if v < 0.50:
            return "PETIT"
        if v < 0.75:
            return "MOYEN"
        return "GRAND"

    def wick_class(v):
        if pd.isna(v):
            return "NA"
        if v < 15:
            return "FAIBLE"
        if v < 40:
            return "MOYENNE"
        return "FORTE"

    x["pattern_direction_2"] = (
        x["candle_2_direction"].map(direction)
    )

    x["pattern_direction_1"] = (
        x["candle_1_direction"].map(direction)
    )

    x["pattern_body_2"] = (
        x["candle_2_body_pct"].map(size_class)
    )

    x["pattern_body_1"] = (
        x["candle_1_body_pct"].map(size_class)
    )

    x["pattern_wick_2"] = (
        x["candle_2_upper_pct"].map(wick_class)
    )

    x["pattern_wick_1"] = (
        x["candle_1_upper_pct"].map(wick_class)
    )

    x["pattern_range"] = np.select(
        [
            x["pair_range_ratio"] < 0.5,
            x["pair_range_ratio"] < 1,
            x["pair_range_ratio"] < 1.5
        ],
        [
            "COMPRESSION",
            "DIMINUTION",
            "STABLE"
        ],
        default="EXPANSION"
    )

    x["pattern_key"] = (
        x["pattern_direction_2"].astype(str) + "_" +
        x["pattern_direction_1"].astype(str) + "_" +
        x["pattern_body_2"].astype(str) + "_" +
        x["pattern_body_1"].astype(str) + "_" +
        x["pattern_wick_2"].astype(str) + "_" +
        x["pattern_wick_1"].astype(str) + "_" +
        x["pattern_range"].astype(str)
    )

    return x


# ============================================================
# STATISTIQUES DES CONFIGURATIONS
# ============================================================

def calculate_statistics(pairs):

    if pairs.empty:
        return pd.DataFrame()

    stats = (
        pairs.groupby("pattern_key")
        .agg(
            occurrences=("target_spike", "size"),
            spikes=("target_spike", "sum"),
            average_range=("target_range", "mean"),
            average_spike_ratio=("target_spike_ratio", "mean")
        )
        .reset_index()
    )

    stats["no_spike"] = (
        stats["occurrences"] - stats["spikes"]
    )

    stats["spike_rate_pct"] = (
        stats["spikes"] /
        stats["occurrences"] * 100
    )

    baseline = pairs["target_spike"].mean() * 100

    stats["global_baseline_pct"] = baseline

    stats["difference_vs_baseline"] = (
        stats["spike_rate_pct"] - baseline
    )

    stats["relative_lift"] = (
        stats["spike_rate_pct"] / baseline
        if baseline > 0 else np.nan
    )

    # Classement seulement si l'échantillon est suffisant.
    stats["eligible"] = (
        stats["occurrences"] >= MIN_PATTERN_COUNT
    )

    stats = stats.sort_values(
        ["eligible", "spike_rate_pct", "occurrences"],
        ascending=[False, False, False]
    )

    return stats


# ============================================================
# COMPARAISON DES GROUPES
# ============================================================

def compare_groups(pairs):

    numeric = [
        c for c in pairs.select_dtypes(
            include=[np.number]
        ).columns
        if c not in [
            "outcome_epoch",
            "candle_2_epoch",
            "candle_1_epoch",
            "target_spike",
            "target_range",
            "target_spike_ratio"
        ]
    ]

    records = []

    for col in numeric:

        before = pairs.loc[
            pairs["target_spike"] == 1, col
        ].dropna()

        normal = pairs.loc[
            pairs["target_spike"] == 0, col
        ].dropna()

        if len(before) == 0 or len(normal) == 0:
            continue

        mean_spike = float(before.mean())
        mean_normal = float(normal.mean())

        std_normal = float(normal.std())

        records.append({
            "feature": col,

            "spike_sample": len(before),
            "normal_sample": len(normal),

            "mean_before_spike": mean_spike,
            "mean_without_spike": mean_normal,

            "median_before_spike": float(before.median()),
            "median_without_spike": float(normal.median()),

            "difference": mean_spike - mean_normal,

            "difference_pct": (
                safe_div(
                    mean_spike - mean_normal,
                    abs(mean_normal)
                ) * 100
            ),

            "standardized_difference": (
                (mean_spike - mean_normal) / std_normal
                if std_normal > 0 else np.nan
            )
        })

    result = pd.DataFrame(records)

    if not result.empty:
        result["absolute_effect"] = (
            result["standardized_difference"].abs()
        )

        result = result.sort_values(
            "absolute_effect",
            ascending=False
        )

    return result


# ============================================================
# VALIDATION CHRONOLOGIQUE
# ============================================================

def chronological_validation(pairs):

    if len(pairs) < 100:
        return pd.DataFrame()

    x = pairs.sort_values(
        "outcome_epoch"
    ).reset_index(drop=True)

    split = int(len(x) * 0.70)

    train = x.iloc[:split]
    test = x.iloc[split:]

    train_stats = (
        train.groupby("pattern_key")
        .agg(
            train_count=("target_spike", "size"),
            train_spikes=("target_spike", "sum")
        )
        .reset_index()
    )

    train_stats["train_rate"] = (
        train_stats["train_spikes"] /
        train_stats["train_count"]
    )

    train_stats = train_stats[
        train_stats["train_count"] >= MIN_PATTERN_COUNT
    ]

    test_stats = (
        test.groupby("pattern_key")
        .agg(
            test_count=("target_spike", "size"),
            test_spikes=("target_spike", "sum")
        )
        .reset_index()
    )

    test_stats["test_rate"] = (
        test_stats["test_spikes"] /
        test_stats["test_count"]
    )

    result = train_stats.merge(
        test_stats,
        on="pattern_key",
        how="inner"
    )

    result["train_rate_pct"] = (
        result["train_rate"] * 100
    )

    result["test_rate_pct"] = (
        result["test_rate"] * 100
    )

    result["rate_difference"] = (
        result["test_rate_pct"] -
        result["train_rate_pct"]
    )

    return result.sort_values(
        ["test_rate_pct", "test_count"],
        ascending=[False, False]
    )


# ============================================================
# RAPPORT TELEGRAM
# ============================================================

def send_telegram(message):

    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    chat_id = os.getenv("TELEGRAM_CHAT_ID", "").strip()

    if not token or not chat_id:
        logging.warning("Secrets Telegram absents.")
        return

    url = (
        f"https://api.telegram.org/bot{token}/sendMessage"
    )

    payload = urllib.parse.urlencode({
        "chat_id": chat_id,
        "text": message,
        "disable_web_page_preview": "true"
    }).encode()

    request = urllib.request.Request(
        url,
        data=payload,
        method="POST"
    )

    with urllib.request.urlopen(
        request, timeout=30
    ) as response:

        result = json.loads(
            response.read().decode("utf-8")
        )

    if not result.get("ok"):
        raise RuntimeError(
            f"Erreur Telegram : {result}"
        )


def build_report(candles, ticks, pairs, stats, comparison, validation):

    last = candles.iloc[-1]

    spike_count = int(
        pairs["target_spike"].sum()
    )

    total = len(pairs)

    baseline = (
        spike_count / total * 100
        if total else 0
    )

    tick_coverage = 0

    if not ticks.empty:
        tick_coverage = (
            pairs["candle_1_epoch"].isin(
                ticks["minute_epoch"]
            ).sum()
        )

    lines = [
        "🔬 BOOM1000 — ANALYSE MICROSCOPIQUE",
        "",
        f"🕒 Actualisation : {datetime.now(timezone.utc).strftime('%Y-%m-%d %H:%M UTC')}",
        f"📚 Bougies M1 : {len(candles):,}",
        f"⚡ Ticks enregistrés : {len(ticks):,}",
        f"📊 Paires analysées : {total:,}",
        "",
        "SPIKES",
        f"🟢 Spikes détectés : {spike_count:,}",
        f"📈 Taux global : {baseline:.2f}%",
        "",
        "COUVERTURE TICKS",
        f"Minutes avec ticks pour la bougie -1 : {tick_coverage:,}",
        "",
        "DERNIÈRE BOUGIE",
        f"Open : {last['open']}",
        f"High : {last['high']}",
        f"Low : {last['low']}",
        f"Close : {last['close']}",
        f"Amplitude : {last['high'] - last['low']}",
        "",
        "MEILLEURES CONFIGURATIONS"
    ]

    eligible = stats[
        stats["eligible"] == True
    ].head(5) if not stats.empty else pd.DataFrame()

    if eligible.empty:
        lines.append("Pas encore assez d'occurrences.")
    else:
        for _, row in eligible.iterrows():

            lines.append(
                f"• {row['pattern_key']}\n"
                f"  Occurrences : {int(row['occurrences'])}\n"
                f"  Spikes : {int(row['spikes'])}\n"
                f"  Taux : {row['spike_rate_pct']:.2f}%\n"
                f"  Écart baseline : {row['difference_vs_baseline']:+.2f} points"
            )

    lines += [
        "",
        "VALIDATION CHRONOLOGIQUE"
    ]

    if validation.empty:
        lines.append("Échantillon insuffisant.")
    else:
        stable = validation.head(3)

        for _, row in stable.iterrows():
            lines.append(
                f"• {row['pattern_key']}\n"
                f"  Entraînement : {row['train_rate_pct']:.2f}%\n"
                f"  Test futur : {row['test_rate_pct']:.2f}%\n"
                f"  Cas test : {int(row['test_count'])}"
            )

    lines += [
        "",
        "ℹ️ Analyse statistique historique, pas une prédiction garantie.",
        "Les ticks ne sont interprétables que sur les minutes réellement couvertes."
    ]

    return "\n".join(lines)


# ============================================================
# EXPORT CSV
# ============================================================

def export_results(candles, ticks, tick_df, pairs,
                   stats, comparison, validation):

    candles.to_csv(
        OUT / "candles_features.csv",
        index=False
    )

    if not ticks.empty:
        ticks.to_csv(
            OUT / "ticks_individuels.csv",
            index=False
        )

    if not tick_df.empty:
        tick_df.to_csv(
            OUT / "ticks_par_minute.csv",
            index=False
        )

    pairs.to_csv(
        OUT / "analyse_detaillee.csv",
        index=False
    )

    stats.to_csv(
        OUT / "combinaisons_statistiques.csv",
        index=False
    )

    comparison.to_csv(
        OUT / "comparaison_spike_normal.csv",
        index=False
    )

    validation.to_csv(
        OUT / "validation_chronologique.csv",
        index=False
    )


# ============================================================
# MAIN
# ============================================================

def main():

    logging.info("Chargement des bougies...")
    candles = load_candles()

    logging.info("Chargement des ticks...")
    ticks = load_ticks()

    logging.info("Analyse des ticks par minute...")
    tick_df = tick_features(ticks)

    logging.info("Détection des spikes...")
    candles = detect_spikes(candles)

    logging.info("Analyse des deux bougies précédentes...")
    pairs = build_pairs(candles, tick_df)

    logging.info("Construction des configurations...")
    pairs = add_patterns(pairs)

    logging.info("Calcul des statistiques...")
    stats = calculate_statistics(pairs)

    logging.info("Comparaison des caractéristiques...")
    comparison = compare_groups(pairs)

    logging.info("Validation chronologique...")
    validation = chronological_validation(pairs)

    export_results(
        candles,
        ticks,
        tick_df,
        pairs,
        stats,
        comparison,
        validation
    )

    report = build_report(
        candles,
        ticks,
        pairs,
        stats,
        comparison,
        validation
    )

    (OUT / "rapport.txt").write_text(
        report,
        encoding="utf-8"
    )

    metadata = {
        "symbol": "BOOM1000",
        "timeframe": "M1",
        "candles": len(candles),
        "ticks": len(ticks),
        "pairs": len(pairs),
        "spikes": int(pairs["target_spike"].sum()),
        "generated_at": datetime.now(
            timezone.utc
        ).isoformat()
    }

    (OUT / "metadata.json").write_text(
        json.dumps(metadata, indent=2),
        encoding="utf-8"
    )

    logging.info("Envoi Telegram...")
    send_telegram(report)

    logging.info("Analyse terminée.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:

        logging.exception("ERREUR ANALYSE")

        try:
            send_telegram(
                "🚨 BOOM1000 — ERREUR ANALYSE\n"
                f"{type(exc).__name__}: {exc}"
            )
        except Exception:
            pass

        raise