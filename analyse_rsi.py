# ============================================================
# BOOM1000 - V4 MICRO SPIKE DISCOVERY
# Analyse des conditions AVANT une grosse bougie verte
#
# C1 = bougie immédiatement avant le spike
# C2 = deuxième bougie avant le spike
#
# AUCUNE information future utilisée dans les features.
# AUCUNE mesure de taille du corps des bougies.
# RSI uniquement de 1 à 5.
#
# V1 / V2 / V3 conservées.
# Les résultats historiques ne sont jamais supprimés.
# ============================================================

import os
import glob
import json
import time
import hashlib
import urllib.request
import urllib.parse
import warnings

from datetime import datetime, timezone

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

# ============================================================
# CONFIGURATION
# ============================================================

VERSION = "V4"

BASE_DIR = "."

CANDLE_FILE = "data/boom1000_candles.csv"
TICK_FOLDER = "data/ticks"

RESULT_FOLDER = "results"

MAX_COMBINATION_DEPTH = 8

MIN_TRAIN_SUPPORT = 25
MIN_VALID_SUPPORT = 10

MAX_SINGLE_RULES = 150
BEAM_WIDTH = 60
MAX_EXPANSIONS_PER_DEPTH = 5000

SPIKE_MULTIPLIER = 2.5
SPIKE_LOOKBACK = 60

TRAIN_RATIO = 0.60
VALID_RATIO = 0.20

RSI_PERIODS = range(1, 6)

EMA_PERIODS = range(1, 51)

ATR_PERIODS = range(1, 11)

ROC_PERIODS = range(1, 11)

MOMENTUM_PERIODS = range(1, 11)

WMA_PERIODS = range(2, 31)

HMA_PERIODS = range(2, 21)

CCI_PERIODS = range(2, 21)

STOCH_PERIODS = range(1, 11)

BB_PERIODS = range(3, 21)

QUANTILES = [
    0.10,
    0.20,
    0.30,
    0.40,
    0.50,
    0.60,
    0.70,
    0.80,
    0.90
]

os.makedirs(RESULT_FOLDER, exist_ok=True)


# ============================================================
# UTILITAIRES
# ============================================================

def log(message):
    print(
        datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC"),
        "|",
        message,
        flush=True
    )


def safe_div(a, b):
    return a / (b + 1e-12)


def timestamp_to_seconds(series):

    numeric = pd.to_numeric(series, errors="coerce")

    if numeric.notna().mean() > 0.80:

        median = numeric.dropna().median()

        if median > 1e12:
            numeric = numeric / 1000

        elif median > 1e10:
            numeric = numeric / 1000

        return numeric

    parsed = pd.to_datetime(
        series,
        errors="coerce",
        utc=True
    )

    return parsed.astype("int64") / 1e9


def detect_column(df, candidates):

    lookup = {
        str(c).lower().strip(): c
        for c in df.columns
    }

    for candidate in candidates:

        if candidate.lower() in lookup:
            return lookup[candidate.lower()]

    return None


# ============================================================
# CHARGEMENT DES BOUGIES
# ============================================================

def load_candles():

    if not os.path.exists(CANDLE_FILE):
        raise FileNotFoundError(CANDLE_FILE)

    df = pd.read_csv(CANDLE_FILE)

    if df.empty:
        raise ValueError("Fichier bougies vide.")

    time_col = detect_column(
        df,
        [
            "epoch",
            "timestamp",
            "time",
            "datetime",
            "date"
        ]
    )

    open_col = detect_column(df, ["open", "o"])
    high_col = detect_column(df, ["high", "h"])
    low_col = detect_column(df, ["low", "l"])
    close_col = detect_column(df, ["close", "c"])

    if not all([
        time_col,
        open_col,
        high_col,
        low_col,
        close_col
    ]):
        raise ValueError(
            "Colonnes OHLC ou timestamp introuvables."
        )

    result = pd.DataFrame()

    result["timestamp"] = timestamp_to_seconds(
        df[time_col]
    )

    result["open"] = pd.to_numeric(
        df[open_col],
        errors="coerce"
    )

    result["high"] = pd.to_numeric(
        df[high_col],
        errors="coerce"
    )

    result["low"] = pd.to_numeric(
        df[low_col],
        errors="coerce"
    )

    result["close"] = pd.to_numeric(
        df[close_col],
        errors="coerce"
    )

    result = result.dropna()

    result = result.sort_values("timestamp")

    result = result.drop_duplicates(
        "timestamp",
        keep="last"
    )

    # Par défaut, timestamp = ouverture de la bougie.
    # Si ton collecteur enregistre l'heure de clôture,
    # définir CANDLE_TIMESTAMP_MODE=close dans GitHub.

    mode = os.getenv(
        "CANDLE_TIMESTAMP_MODE",
        "open"
    ).lower()

    if mode == "close":
        result["minute"] = (
            np.floor(result["timestamp"] / 60) - 1
        ).astype("int64")

    else:
        result["minute"] = (
            np.floor(result["timestamp"] / 60)
        ).astype("int64")

    result = result.reset_index(drop=True)

    log(f"Bougies chargées : {len(result)}")

    return result


# ============================================================
# CHARGEMENT ET AGRÉGATION DES TICKS
# ============================================================

def load_ticks():

    files = glob.glob(
        os.path.join(TICK_FOLDER, "*.csv")
    )

    if not files:
        log("Aucun fichier tick disponible.")
        return None

    frames = []

    for file in files:

        try:

            df = pd.read_csv(file)

            if df.empty:
                continue

            time_col = detect_column(
                df,
                [
                    "time_msc",
                    "epoch",
                    "timestamp",
                    "time",
                    "datetime",
                    "date"
                ]
            )

            if time_col is None:
                continue

            price_col = detect_column(
                df,
                [
                    "last",
                    "price",
                    "quote",
                    "rate",
                    "bid",
                    "close",
                    "tick"
                ]
            )

            if price_col is not None:

                price = pd.to_numeric(
                    df[price_col],
                    errors="coerce"
                )

            else:

                bid_col = detect_column(
                    df,
                    ["bid"]
                )

                ask_col = detect_column(
                    df,
                    ["ask"]
                )

                if bid_col and ask_col:

                    bid = pd.to_numeric(
                        df[bid_col],
                        errors="coerce"
                    )

                    ask = pd.to_numeric(
                        df[ask_col],
                        errors="coerce"
                    )

                    price = (bid + ask) / 2

                else:
                    continue

            temp = pd.DataFrame()

            temp["timestamp"] = timestamp_to_seconds(
                df[time_col]
            )

            temp["price"] = price

            temp = temp.dropna()

            if not temp.empty:
                frames.append(temp)

        except Exception as e:

            log(
                f"Fichier tick ignoré : {file} | {e}"
            )

    if not frames:
        log("Impossible de lire les ticks.")
        return None

    ticks = pd.concat(
        frames,
        ignore_index=True
    )

    ticks = ticks.sort_values("timestamp")

    # On ne supprime que les doublons exacts.
    ticks = ticks.drop_duplicates(
        ["timestamp", "price"]
    )

    ticks["minute"] = (
        np.floor(ticks["timestamp"] / 60)
    ).astype("int64")

    ticks["delta"] = ticks["price"].diff()

    ticks["abs_delta"] = ticks["delta"].abs()

    ticks["positive"] = (
        ticks["delta"] > 0
    ).astype(int)

    ticks["negative"] = (
        ticks["delta"] < 0
    ).astype(int)

    ticks["zero"] = (
        ticks["delta"] == 0
    ).astype(int)

    ticks["positive_move"] = (
        ticks["delta"].clip(lower=0)
    )

    ticks["negative_move"] = (
        -ticks["delta"].clip(upper=0)
    )

    ticks["interval"] = (
        ticks.groupby("minute")["timestamp"]
        .diff()
    )

    grouped = ticks.groupby("minute")

    result = grouped.agg(

        tick_count=("price", "count"),

        tick_high=("price", "max"),

        tick_low=("price", "min"),

        tick_first=("price", "first"),

        tick_last=("price", "last"),

        positive_ticks=("positive", "sum"),

        negative_ticks=("negative", "sum"),

        zero_ticks=("zero", "sum"),

        gross_movement=("abs_delta", "sum"),

        positive_movement=("positive_move", "sum"),

        negative_movement=("negative_move", "sum"),

        average_interval=("interval", "mean"),

        median_interval=("interval", "median"),

        interval_std=("interval", "std"),

    ).reset_index()

    result["tick_range"] = (
        result["tick_high"] - result["tick_low"]
    )

    result["tick_net"] = (
        result["tick_last"] - result["tick_first"]
    )

    result["tick_pressure"] = safe_div(
        result["positive_ticks"]
        - result["negative_ticks"],
        result["positive_ticks"]
        + result["negative_ticks"]
    )

    result["movement_pressure"] = safe_div(
        result["positive_movement"]
        - result["negative_movement"],
        result["gross_movement"]
    )

    result["tick_frequency"] = safe_div(
        result["tick_count"],
        60
    )

    result["tick_speed"] = safe_div(
        result["gross_movement"],
        60
    )

    result["tick_efficiency"] = safe_div(
        result["tick_net"].abs(),
        result["gross_movement"]
    )

    result["tick_range_ratio"] = safe_div(
        result["tick_range"],
        result["gross_movement"]
    )

    result = result.replace(
        [np.inf, -np.inf],
        np.nan
    )

    log(f"Ticks chargés : {len(ticks)}")

    log(
        f"Minutes avec ticks : {len(result)}"
    )

    return result


# ============================================================
# INDICATEURS TECHNIQUES
# ============================================================

def calculate_rsi(series, period):

    delta = series.diff()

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

    rs = safe_div(
        avg_gain,
        avg_loss
    )

    return 100 - (100 / (1 + rs))


def calculate_wma(series, period):

    weights = np.arange(
        1,
        period + 1
    )

    return series.rolling(
        period
    ).apply(
        lambda x: np.dot(x, weights) / weights.sum(),
        raw=True
    )


def calculate_hma(series, period):

    half = max(1, period // 2)

    root = max(
        1,
        int(np.sqrt(period))
    )

    raw = (
        2 * calculate_wma(series, half)
        - calculate_wma(series, period)
    )

    return calculate_wma(
        raw,
        root
    )


def calculate_cci(df, period):

    typical = (
        df["high"]
        + df["low"]
        + df["close"]
    ) / 3

    mean = typical.rolling(period).mean()

    deviation = typical.rolling(
        period
    ).apply(
        lambda x: np.mean(
            np.abs(x - np.mean(x))
        ),
        raw=True
    )

    return safe_div(
        typical - mean,
        0.015 * deviation
    )


# ============================================================
# FEATURES DES BOUGIES
# ============================================================

def build_candle_features(df):

    f = pd.DataFrame(index=df.index)

    o = df["open"]
    h = df["high"]
    l = df["low"]
    c = df["close"]

    candle_range = h - l

    upper_wick = h - np.maximum(o, c)

    lower_wick = np.minimum(o, c) - l

    f["range"] = candle_range

    f["upper_wick"] = upper_wick

    f["lower_wick"] = lower_wick

    f["upper_wick_ratio"] = safe_div(
        upper_wick,
        candle_range
    )

    f["lower_wick_ratio"] = safe_div(
        lower_wick,
        candle_range
    )

    f["wick_balance"] = safe_div(
        upper_wick - lower_wick,
        candle_range
    )

    f["close_position"] = safe_div(
        c - l,
        candle_range
    )

    f["open_position"] = safe_div(
        o - l,
        candle_range
    )

    f["high_close_distance"] = safe_div(
        h - c,
        candle_range
    )

    f["close_low_distance"] = safe_div(
        c - l,
        candle_range
    )

    f["green"] = (
        c > o
    ).astype(float)

    f["red"] = (
        c < o
    ).astype(float)

    f["range_change"] = candle_range.pct_change()

    f["range_acceleration"] = (
        f["range_change"].diff()
    )

    for period in [2, 3, 5, 10, 20, 30, 50]:

        f[f"range_mean_{period}"] = (
            candle_range.rolling(period).mean()
        )

        f[f"range_std_{period}"] = (
            candle_range.rolling(period).std()
        )

        f[f"range_ratio_{period}"] = safe_div(
            candle_range,
            f[f"range_mean_{period}"]
        )

        f[f"range_position_{period}"] = safe_div(
            candle_range
            - candle_range.rolling(period).min(),
            candle_range.rolling(period).max()
            - candle_range.rolling(period).min()
        )

    return f


# ============================================================
# INDICATEURS
# ============================================================

def build_indicators(df):

    f = pd.DataFrame(index=df.index)

    close = df["close"]

    high = df["high"]

    low = df["low"]

    candle_range = high - low

    # EMA 1 à 50

    emas = {}

    for period in EMA_PERIODS:

        ema = close.ewm(
            span=period,
            adjust=False
        ).mean()

        emas[period] = ema

        f[f"ema_distance_{period}"] = safe_div(
            close - ema,
            close
        )

        f[f"ema_slope_{period}"] = (
            ema.diff()
        )

        f[f"ema_acceleration_{period}"] = (
            ema.diff().diff()
        )

    # Écarts entre EMA

    for a in range(1, 51):

        for b in range(a + 1, 51):

            if b - a not in [2, 5, 10, 20, 30, 40, 49]:
                continue

            f[f"ema_spread_{a}_{b}"] = safe_div(
                emas[a] - emas[b],
                close
            )

    # RSI 1 à 5 uniquement

    for period in RSI_PERIODS:

        f[f"rsi_{period}"] = calculate_rsi(
            close,
            period
        )

    # ATR

    previous_close = close.shift(1)

    tr = pd.concat(
        [
            high - low,
            (high - previous_close).abs(),
            (low - previous_close).abs()
        ],
        axis=1
    ).max(axis=1)

    for period in ATR_PERIODS:

        atr = tr.rolling(period).mean()

        f[f"atr_{period}"] = atr

        f[f"atr_ratio_{period}"] = safe_div(
            atr,
            close
        )

        f[f"atr_change_{period}"] = atr.diff()

    # ROC

    for period in ROC_PERIODS:

        f[f"roc_{period}"] = (
            close.pct_change(period)
        )

    # Momentum

    for period in MOMENTUM_PERIODS:

        f[f"momentum_{period}"] = (
            close - close.shift(period)
        )

    # WMA

    for period in WMA_PERIODS:

        wma = calculate_wma(
            close,
            period
        )

        f[f"wma_distance_{period}"] = safe_div(
            close - wma,
            close
        )

    # HMA

    for period in HMA_PERIODS:

        hma = calculate_hma(
            close,
            period
        )

        f[f"hma_distance_{period}"] = safe_div(
            close - hma,
            close
        )

    # CCI

    for period in CCI_PERIODS:

        f[f"cci_{period}"] = calculate_cci(
            df,
            period
        )

    # Stochastique

    for period in STOCH_PERIODS:

        lowest = low.rolling(period).min()

        highest = high.rolling(period).max()

        f[f"stoch_{period}"] = safe_div(
            close - lowest,
            highest - lowest
        ) * 100

    # Bollinger

    for period in BB_PERIODS:

        mean = close.rolling(period).mean()

        std = close.rolling(period).std()

        upper = mean + 2 * std

        lower = mean - 2 * std

        f[f"bb_width_{period}"] = safe_div(
            upper - lower,
            mean
        )

        f[f"bb_position_{period}"] = safe_div(
            close - lower,
            upper - lower
        )

    return f


# ============================================================
# FEATURES MICRO-TICKS
# ============================================================

def merge_tick_features(candles, ticks):

    if ticks is None:

        log("Analyse sans features ticks.")

        return candles

    result = candles.merge(
        ticks,
        on="minute",
        how="left"
    )

    return result


# ============================================================
# CONSTRUCTION C1 / C2
# ============================================================

def build_previous_features(df, features):

    result = pd.DataFrame(index=df.index)

    # Toutes les features sont calculées sur la bougie
    # courante, puis décalées pour obtenir C1 et C2.

    for column in features.columns:

        series = features[column]

        result[f"c1_{column}"] = series.shift(1)

        result[f"c2_{column}"] = series.shift(2)

        result[f"diff_{column}"] = (
            series.shift(1) - series.shift(2)
        )

        result[f"change_{column}"] = safe_div(
            series.shift(1) - series.shift(2),
            series.shift(2).abs()
        )

    # Relations entre C1 et C2

    result["c1_c2_range_ratio"] = safe_div(
        features["range"].shift(1),
        features["range"].shift(2)
    )

    result["c1_c2_wick_difference"] = (
        features["upper_wick_ratio"].shift(1)
        - features["upper_wick_ratio"].shift(2)
    )

    result["c1_c2_close_position_difference"] = (
        features["close_position"].shift(1)
        - features["close_position"].shift(2)
    )

    result["c1_c2_green_transition"] = (
        features["green"].shift(1)
        - features["green"].shift(2)
    )

    result["c1_c2_red_transition"] = (
        features["red"].shift(1)
        - features["red"].shift(2)
    )

    return result


# ============================================================
# DÉTECTION DES SPIKES
# ============================================================

def detect_spikes(df):

    candle_range = (
        df["high"] - df["low"]
    )

    previous_median = candle_range.shift(1).rolling(
        SPIKE_LOOKBACK,
        min_periods=20
    ).median()

    threshold = (
        previous_median * SPIKE_MULTIPLIER
    )

    green = (
        df["close"] > df["open"]
    )

    spike = (
        green
        & (candle_range >= threshold)
    )

    return spike.astype(int)


# ============================================================
# RÈGLES V1 ET V2
# ============================================================

def calculate_reference_rules(data):

    references = {}

    if "c1_rsi_4" in data.columns:

        if "c1_close_position" in data.columns:

            references["V1"] = (
                (data["c1_rsi_4"] >= 89)
                & (data["c1_close_position"] >= 0.8)
            )

    if (
        "c1_rsi_4" in data.columns
        and "c1_rsi_5" in data.columns
        and "c1_close_position" in data.columns
    ):

        references["V2"] = (
            (data["c1_rsi_4"] >= 89)
            & (data["c1_rsi_5"] >= 89)
            & (data["c1_close_position"] >= 0.8)
        )

    return references


# ============================================================
# MASQUES ET DÉDUPLICATION
# ============================================================

def mask_hash(mask):

    packed = np.packbits(
        np.asarray(mask, dtype=np.uint8)
    )

    return hashlib.sha256(
        packed.tobytes()
    ).hexdigest()


def evaluate_mask(mask, target, indices):

    selected = np.asarray(mask)[indices]

    y = np.asarray(target)[indices]

    support = int(selected.sum())

    if support == 0:
        return None

    spikes = int(y[selected].sum())

    rate = spikes / support

    return {
        "support": support,
        "spikes": spikes,
        "rate": rate
    }


# ============================================================
# SCORE DES CONFIGURATIONS
# ============================================================

def score_result(result, baseline):

    if result is None:
        return -999

    support = result["support"]

    rate = result["rate"]

    if support < MIN_TRAIN_SUPPORT:
        return -999

    lift = rate - baseline

    # Pénalisation des configurations à faible effectif.
    confidence = np.sqrt(
        support / (support + 100)
    )

    return lift * confidence


# ============================================================
# CRÉATION DES CONDITIONS
# ============================================================

def generate_single_conditions(data, train_indices):

    conditions = []

    excluded = {
        "spike",
        "timestamp",
        "minute",
        "open",
        "high",
        "low",
        "close"
    }

    for column in data.columns:

        if column in excluded:
            continue

        if not pd.api.types.is_numeric_dtype(
            data[column]
        ):
            continue

        values = data[column].to_numpy(
            dtype=float
        )

        train_values = values[train_indices]

        train_values = train_values[
            np.isfinite(train_values)
        ]

        if len(train_values) < 100:
            continue

        if np.nanstd(train_values) < 1e-12:
            continue

        thresholds = np.unique(
            np.quantile(
                train_values,
                QUANTILES
            )
        )

        for threshold in thresholds:

            if not np.isfinite(threshold):
                continue

            for operator in [">=", "<="]:

                if operator == ">=":

                    mask = (
                        np.isfinite(values)
                        & (values >= threshold)
                    )

                else:

                    mask = (
                        np.isfinite(values)
                        & (values <= threshold)
                    )

                train_support = int(
                    mask[train_indices].sum()
                )

                if train_support < MIN_TRAIN_SUPPORT:
                    continue

                if train_support > len(train_indices) * 0.95:
                    continue

                conditions.append({

                    "name": (
                        f"{column}{operator}"
                        f"{threshold:.12g}"
                    ),

                    "column": column,

                    "operator": operator,

                    "threshold": float(threshold),

                    "mask": mask

                })

    log(
        f"Conditions simples générées : {len(conditions)}"
    )

    return conditions


# ============================================================
# RECHERCHE DES CONFIGURATIONS
# ============================================================

def search_combinations(
    data,
    target,
    train_indices,
    valid_indices
):

    baseline = float(
        np.mean(target[train_indices])
    )

    valid_baseline = float(
        np.mean(target[valid_indices])
    )

    log(
        f"Baseline train : {baseline:.4%}"
    )

    log(
        f"Baseline validation : {valid_baseline:.4%}"
    )

    conditions = generate_single_conditions(
        data,
        train_indices
    )

    # Évaluation des conditions simples.

    singles = []

    seen_masks = set()

    actual_evaluations = 0

    for condition in conditions:

        mask = condition["mask"]

        key = mask_hash(
            mask[train_indices]
        )

        if key in seen_masks:
            continue

        seen_masks.add(key)

        actual_evaluations += 1

        train_result = evaluate_mask(
            mask,
            target,
            train_indices
        )

        valid_result = evaluate_mask(
            mask,
            target,
            valid_indices
        )

        if train_result is None:
            continue

        if valid_result is None:
            continue

        if valid_result["support"] < MIN_VALID_SUPPORT:
            continue

        train_score = score_result(
            train_result,
            baseline
        )

        valid_score = score_result(
            valid_result,
            valid_baseline
        )

        singles.append({

            "conditions": [condition],

            "mask": mask,

            "train": train_result,

            "validation": valid_result,

            "train_score": train_score,

            "validation_score": valid_score

        })

    singles.sort(
        key=lambda x: (
            x["validation_score"],
            x["validation"]["support"]
        ),
        reverse=True
    )

    singles = singles[:MAX_SINGLE_RULES]

    log(
        f"Conditions simples retenues : {len(singles)}"
    )

    # Recherche par Beam Search.

    beam = singles[:BEAM_WIDTH]

    all_results = []

    for item in singles:

        all_results.append(item)

    for depth in range(2, MAX_COMBINATION_DEPTH + 1):

        log(
            f"Recherche profondeur {depth}"
        )

        next_beam = []

        expanded = 0

        depth_seen = set()

        for parent in beam:

            if expanded >= MAX_EXPANSIONS_PER_DEPTH:
                break

            used_columns = {
                x["column"]
                for x in parent["conditions"]
            }

            for condition in conditions:

                if expanded >= MAX_EXPANSIONS_PER_DEPTH:
                    break

                if condition["column"] in used_columns:
                    continue

                expanded += 1

                combined = (
                    parent["mask"]
                    & condition["mask"]
                )

                key = mask_hash(
                    combined[train_indices]
                )

                if key in seen_masks:
                    continue

                if key in depth_seen:
                    continue

                seen_masks.add(key)

                depth_seen.add(key)

                actual_evaluations += 1

                train_result = evaluate_mask(
                    combined,
                    target,
                    train_indices
                )

                if train_result is None:
                    continue

                if train_result["support"] < MIN_TRAIN_SUPPORT:
                    continue

                valid_result = evaluate_mask(
                    combined,
                    target,
                    valid_indices
                )

                if valid_result is None:
                    continue

                if valid_result["support"] < MIN_VALID_SUPPORT:
                    continue

                train_score = score_result(
                    train_result,
                    baseline
                )

                valid_score = score_result(
                    valid_result,
                    valid_baseline
                )

                new_conditions = (
                    parent["conditions"]
                    + [condition]
                )

                item = {

                    "conditions": new_conditions,

                    "mask": combined,

                    "train": train_result,

                    "validation": valid_result,

                    "train_score": train_score,

                    "validation_score": valid_score

                }

                all_results.append(item)

                next_beam.append(item)

        next_beam.sort(
            key=lambda x: (
                x["validation_score"],
                x["validation"]["support"]
            ),
            reverse=True
        )

        beam = next_beam[:BEAM_WIDTH]

        log(
            f"Profondeur {depth} : "
            f"{expanded} extensions examinées | "
            f"{len(next_beam)} candidates"
        )

        if not beam:
            break

    log(
        f"Masques uniques réellement évalués : "
        f"{actual_evaluations}"
    )

    return all_results, actual_evaluations


# ============================================================
# EXPORT DES RÉSULTATS
# ============================================================

def export_results(
    results,
    data,
    target,
    test_indices,
    output_dir
):

    rows = []

    test_baseline = float(
        np.mean(target[test_indices])
    )

    # Classement basé sur validation seulement.
    # Le test ne sert PAS à choisir les configurations.

    results = sorted(
        results,
        key=lambda x: (
            x["validation_score"],
            x["validation"]["support"]
        ),
        reverse=True
    )

    exported_masks = set()

    for rank, item in enumerate(results, 1):

        mask = item["mask"]

        key = mask_hash(mask)

        if key in exported_masks:
            continue

        exported_masks.add(key)

        test_result = evaluate_mask(
            mask,
            target,
            test_indices
        )

        if test_result is None:
            continue

        names = [
            x["name"]
            for x in item["conditions"]
        ]

        rows.append({

            "rank_validation": rank,

            "depth": len(names),

            "conditions": " AND ".join(names),

            "train_n": item["train"]["support"],

            "train_spikes": item["train"]["spikes"],

            "train_rate": item["train"]["rate"],

            "validation_n": item["validation"]["support"],

            "validation_spikes": item["validation"]["spikes"],

            "validation_rate": item["validation"]["rate"],

            "validation_lift_pp": (
                item["validation"]["rate"]
                - float(
                    np.mean(
                        target[
                            :int(len(target) * TRAIN_RATIO)
                        ]
                    )
                )
            ) * 100,

            "test_n": test_result["support"],

            "test_spikes": test_result["spikes"],

            "test_rate": test_result["rate"],

            "test_baseline": test_baseline,

            "test_lift_pp": (
                test_result["rate"]
                - test_baseline
            ) * 100

        })

    result_df = pd.DataFrame(rows)

    if not result_df.empty:

        result_df.to_csv(
            os.path.join(
                output_dir,
                "configurations.csv"
            ),
            index=False
        )

    return result_df


# ============================================================
# RÉFÉRENCES V1 / V2
# ============================================================

def export_references(
    data,
    target,
    train_indices,
    valid_indices,
    test_indices,
    output_dir
):

    references = calculate_reference_rules(data)

    rows = []

    for name, mask in references.items():

        mask = mask.fillna(False).to_numpy()

        train = evaluate_mask(
            mask,
            target,
            train_indices
        )

        valid = evaluate_mask(
            mask,
            target,
            valid_indices
        )

        test = evaluate_mask(
            mask,
            target,
            test_indices
        )

        rows.append({

            "version": name,

            "train_n": train["support"],

            "train_spikes": train["spikes"],

            "train_rate": train["rate"],

            "validation_n": valid["support"],

            "validation_spikes": valid["spikes"],

            "validation_rate": valid["rate"],

            "test_n": test["support"],

            "test_spikes": test["spikes"],

            "test_rate": test["rate"]

        })

    pd.DataFrame(rows).to_csv(
        os.path.join(
            output_dir,
            "references_V1_V2.csv"
        ),
        index=False
    )


# ============================================================
# REGISTRE HISTORIQUE APPEND-ONLY
# ============================================================

def update_registry(result_df, output_dir):

    registry_file = os.path.join(
        RESULT_FOLDER,
        "strategy_registry.csv"
    )

    if result_df.empty:
        return

    new = result_df.copy()

    new["version"] = VERSION

    new["analysis_time_utc"] = datetime.now(
        timezone.utc
    ).isoformat()

    new["output_directory"] = output_dir

    if os.path.exists(registry_file):

        old = pd.read_csv(
            registry_file
        )

        combined = pd.concat(
            [old, new],
            ignore_index=True
        )

    else:

        combined = new

    # On conserve toutes les anciennes versions.
    # On évite seulement les doublons exacts d'enregistrement.

    combined = combined.drop_duplicates(
        [
            "version",
            "analysis_time_utc",
            "conditions"
        ],
        keep="first"
    )

    combined.to_csv(
        registry_file,
        index=False
    )


# ============================================================
# STATISTIQUES
# ============================================================

def create_statistics(
    candles,
    data,
    target,
    actual_evaluations,
    output_dir
):

    tick_columns = [
        c for c in data.columns
        if c.startswith("c1_tick_")
    ]

    tick_coverage = 0

    if tick_columns:

        tick_coverage = int(
            data[tick_columns[0]].notna().sum()
        )

    stats = {

        "version": VERSION,

        "timestamp_utc": datetime.now(
            timezone.utc
        ).isoformat(),

        "candles": int(len(candles)),

        "pairs_analyzed": int(len(data)),

        "spikes": int(target.sum()),

        "global_spike_rate": float(
            target.mean()
        ),

        "ticks_coverage_c1": tick_coverage,

        "features": int(
            data.select_dtypes(
                include=[np.number]
            ).shape[1]
        ),

        "unique_masks_evaluated": int(
            actual_evaluations
        ),

        "max_depth": MAX_COMBINATION_DEPTH

    }

    with open(
        os.path.join(
            output_dir,
            "statistics.json"
        ),
        "w"
    ) as f:

        json.dump(
            stats,
            f,
            indent=4
        )

    return stats


# ============================================================
# RAPPORT TELEGRAM
# ============================================================

def send_telegram(message):

    token = os.getenv(
        "TELEGRAM_BOT_TOKEN"
    )

    chat_id = os.getenv(
        "TELEGRAM_CHAT_ID"
    )

    if not token or not chat_id:

        log("Telegram non configuré.")

        return

    url = (
        f"https://api.telegram.org/bot{token}/sendMessage"
    )

    payload = urllib.parse.urlencode({

        "chat_id": chat_id,

        "text": message,

        "parse_mode": "HTML"

    }).encode()

    try:

        request = urllib.request.Request(
            url,
            data=payload
        )

        with urllib.request.urlopen(
            request,
            timeout=20
        ) as response:

            log(
                f"Telegram : HTTP {response.status}"
            )

    except Exception as e:

        log(
            f"Erreur Telegram : {e}"
        )


# ============================================================
# RAPPORT TEXTE
# ============================================================

def create_report(
    stats,
    result_df,
    output_dir
):

    lines = [

        "🔬 <b>BOOM1000 - V4 MICRO ANALYSIS</b>",

        "",

        f"📊 Bougies : {stats['candles']}",

        f"📈 Paires analysées : {stats['pairs_analyzed']}",

        f"🚀 Spikes verts : {stats['spikes']}",

        (
            "📌 Taux global : "
            f"{stats['global_spike_rate']:.2%}"
        ),

        (
            "🎯 Masques uniques testés : "
            f"{stats['unique_masks_evaluated']}"
        ),

        (
            "🔎 Couverture ticks C1 : "
            f"{stats['ticks_coverage_c1']}"
        ),

        "",

        "<b>TOP CONFIGURATIONS</b>",

    ]

    if result_df.empty:

        lines.append(
            "Aucune configuration exploitable."
        )

    else:

        for _, row in result_df.head(5).iterrows():

            lines.extend([

                "",

                f"#{int(row['rank_validation'])}",

                (
                    f"Validation : "
                    f"{row['validation_rate']:.2%}"
                ),

                (
                    f"Validation N : "
                    f"{int(row['validation_n'])}"
                ),

                (
                    f"Test : "
                    f"{row['test_rate']:.2%}"
                ),

                (
                    f"Test N : "
                    f"{int(row['test_n'])}"
                ),

                (
                    f"Conditions : "
                    f"{row['conditions'][:500]}"
                )

            ])

    lines.extend([

        "",

        "⚠️ Le classement utilise la validation.",

        "Le test reste séparé pour contrôler la robustesse.",

        "",

        f"📁 {output_dir}"

    ])

    return "\n".join(lines)


# ============================================================
# PROGRAMME PRINCIPAL
# ============================================================

def main():

    start = time.time()

    log("DÉMARRAGE BOOM1000 V4")

    # --------------------------------------------------------
    # 1. Charger les bougies
    # --------------------------------------------------------

    candles = load_candles()

    # --------------------------------------------------------
    # 2. Charger les ticks
    # --------------------------------------------------------

    ticks = load_ticks()

    # --------------------------------------------------------
    # 3. Fusionner les ticks
    # --------------------------------------------------------

    candles = merge_tick_features(
        candles,
        ticks
    )

    # --------------------------------------------------------
    # 4. Features bougies
    # --------------------------------------------------------

    candle_features = build_candle_features(
        candles
    )

    # --------------------------------------------------------
    # 5. Indicateurs
    # --------------------------------------------------------

    indicator_features = build_indicators(
        candles
    )

    all_features = pd.concat(

        [
            candle_features,
            indicator_features
        ],

        axis=1

    )

    # --------------------------------------------------------
    # 6. Features ticks
    # --------------------------------------------------------

    tick_columns = [

        c for c in candles.columns

        if c not in [
            "timestamp",
            "minute",
            "open",
            "high",
            "low",
            "close"
        ]

    ]

    tick_features = candles[
        tick_columns
    ].copy()

    # --------------------------------------------------------
    # 7. Features C1 / C2
    # --------------------------------------------------------

    features = pd.concat(

        [
            all_features,
            tick_features
        ],

        axis=1

    )

    features = features.loc[
        :,
        ~features.columns.duplicated()
    ]

    previous_features = build_previous_features(
        candles,
        features
    )

    # --------------------------------------------------------
    # 8. Détection des spikes
    # --------------------------------------------------------

    target = detect_spikes(
        candles
    ).to_numpy()

    # --------------------------------------------------------
    # 9. Dataset final
    # --------------------------------------------------------

    data = pd.concat(

        [
            candles.reset_index(drop=True),
            previous_features.reset_index(drop=True)
        ],

        axis=1

    )

    data = data.loc[
        :,
        ~data.columns.duplicated()
    ]

    data["spike"] = target

    # --------------------------------------------------------
    # 10. Nettoyage des données
    # --------------------------------------------------------

    data = data.replace(
        [np.inf, -np.inf],
        np.nan
    )

    # Les NaN des indicateurs ne sont pas remplacés par zéro.
    # Ils restent exclus des conditions correspondantes.

    data = data.reset_index(
        drop=True
    )

    target = data["spike"].to_numpy(
        dtype=int
    )

    # --------------------------------------------------------
    # 11. Découpage chronologique
    # --------------------------------------------------------

    n = len(data)

    train_end = int(
        n * TRAIN_RATIO
    )

    valid_end = int(
        n * (TRAIN_RATIO + VALID_RATIO)
    )

    train_indices = np.arange(
        0,
        train_end
    )

    valid_indices = np.arange(
        train_end,
        valid_end
    )

    test_indices = np.arange(
        valid_end,
        n
    )

    log(
        f"Train : {len(train_indices)}"
    )

    log(
        f"Validation : {len(valid_indices)}"
    )

    log(
        f"Test : {len(test_indices)}"
    )

    # --------------------------------------------------------
    # 12. Répertoire unique
    # --------------------------------------------------------

    timestamp = datetime.now(
        timezone.utc
    ).strftime("%Y%m%d_%H%M%S")

    output_dir = os.path.join(
        RESULT_FOLDER,
        f"{VERSION}_{timestamp}"
    )

    os.makedirs(
        output_dir,
        exist_ok=True
    )

    # --------------------------------------------------------
    # 13. Sauvegarde dataset
    # --------------------------------------------------------

    data.to_csv(
        os.path.join(
            output_dir,
            "dataset_features.csv"
        ),
        index=False
    )

    # --------------------------------------------------------
    # 14. Recherche V4
    # --------------------------------------------------------

    results, actual_evaluations = search_combinations(

        data=data,

        target=target,

        train_indices=train_indices,

        valid_indices=valid_indices

    )

    # --------------------------------------------------------
    # 15. Export configurations
    # --------------------------------------------------------

    result_df = export_results(

        results=results,

        data=data,

        target=target,

        test_indices=test_indices,

        output_dir=output_dir

    )

    # --------------------------------------------------------
    # 16. Références historiques V1 / V2
    # --------------------------------------------------------

    export_references(

        data=data,

        target=target,

        train_indices=train_indices,

        valid_indices=valid_indices,

        test_indices=test_indices,

        output_dir=output_dir

    )

    # --------------------------------------------------------
    # 17. Statistiques
    # --------------------------------------------------------

    stats = create_statistics(

        candles=candles,

        data=data,

        target=target,

        actual_evaluations=actual_evaluations,

        output_dir=output_dir

    )

    # --------------------------------------------------------
    # 18. Historique permanent
    # --------------------------------------------------------

    update_registry(
        result_df,
        output_dir
    )

    # --------------------------------------------------------
    # 19. Rapport
    # --------------------------------------------------------

    report = create_report(

        stats,

        result_df,

        output_dir

    )

    with open(
        os.path.join(
            output_dir,
            "report.txt"
        ),
        "w",
        encoding="utf-8"
    ) as f:

        f.write(
            report.replace("<b>", "")
            .replace("</b>", "")
        )

    # --------------------------------------------------------
    # 20. Telegram
    # --------------------------------------------------------

    send_telegram(
        report
    )

    # --------------------------------------------------------
    # 21. Fin
    # --------------------------------------------------------

    elapsed = time.time() - start

    log(
        f"ANALYSE TERMINÉE EN {elapsed:.1f} SECONDES"
    )

    log(
        f"Résultats : {output_dir}"
    )


if __name__ == "__main__":

    main()