import os
import glob
import json
import time
import hashlib
import itertools
import urllib.request
import urllib.parse
import warnings

from datetime import datetime, timezone

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")


# ============================================================
# 1. CONFIGURATION
# ============================================================

BASE_DIR = "data"
TICKS_DIR = os.path.join(BASE_DIR, "ticks")
CANDLES_FILE = os.path.join(BASE_DIR, "boom1000_candles.csv")

RESULTS_DIR = "results"
REGISTRY_FILE = os.path.join(
    RESULTS_DIR,
    "strategy_registry.csv"
)

VERSION = "V3_MICRO_SPIKE_DISCOVERY"

SPIKE_MULTIPLIER = 2.5
SPIKE_LOOKBACK = 60

TRAIN_RATIO = 0.60
VALIDATION_RATIO = 0.20

MIN_TRAIN_SAMPLES = 50
MIN_TRAIN_SPIKES = 5

# Recherche combinatoire
MAX_DEPTH = 5
BEAM_WIDTH = 120
MAX_EXPANSIONS_PER_DEPTH = 30000
MAX_SINGLE_CONDITIONS = 500

# Nombre de seuils statistiques
QUANTILES = [
    0.10, 0.20, 0.30, 0.40,
    0.50, 0.60, 0.70, 0.80, 0.90
]

# Indicateurs
EMA_PERIODS = range(1, 51)
RSI_PERIODS = range(1, 6)
ATR_PERIODS = range(1, 11)
ROC_PERIODS = range(1, 11)
MOMENTUM_PERIODS = range(1, 11)
WMA_PERIODS = range(2, 31)
HMA_PERIODS = range(2, 21)
CCI_PERIODS = range(2, 21)
STOCH_PERIODS = range(1, 11)
BB_PERIODS = range(3, 21)

# Paires EMA à comparer
EMA_COMPARE_PERIODS = [
    1, 2, 3, 4, 5, 6, 8, 10,
    12, 15, 20, 25, 30, 40, 50
]

# ============================================================
# 2. OUTILS
# ============================================================

def log(message):
    print(
        f"[{datetime.now().strftime('%H:%M:%S')}] {message}",
        flush=True
    )


def normalize_columns(df):
    df.columns = [
        str(c).strip().lower().replace(" ", "_")
        for c in df.columns
    ]
    return df


def find_column(df, names):
    for name in names:
        if name in df.columns:
            return name
    return None


def convert_timestamp(series):

    numeric = pd.to_numeric(
        series,
        errors="coerce"
    )

    if numeric.notna().mean() > 0.80:

        median = numeric.dropna().median()

        if median > 1e14:
            return numeric / 1_000_000

        if median > 1e11:
            return numeric / 1000

        return numeric

    dates = pd.to_datetime(
        series,
        errors="coerce",
        utc=True
    )

    return dates.astype("int64") / 1e9


def wilson_lower(successes, total):

    if total <= 0:
        return 0.0

    z = 1.96
    p = successes / total

    denominator = 1 + z*z/total

    center = p + z*z/(2*total)

    margin = z * np.sqrt(
        (p*(1-p) + z*z/(4*total))/total
    )

    return max(
        0.0,
        (center-margin)/denominator
    )


def mask_hash(mask):

    packed = np.packbits(mask)

    return hashlib.md5(
        packed.tobytes()
    ).hexdigest()


# ============================================================
# 3. TELEGRAM
# ============================================================

def send_telegram(message):

    token = os.getenv("TELEGRAM_BOT_TOKEN")
    chat_id = os.getenv("TELEGRAM_CHAT_ID")

    if not token or not chat_id:
        log("Telegram non configuré.")
        return False

    url = (
        f"https://api.telegram.org/bot"
        f"{token}/sendMessage"
    )

    # Telegram limite un message à environ 4096 caractères.
    chunks = [
        message[i:i+3900]
        for i in range(0, len(message), 3900)
    ]

    success = True

    for chunk in chunks:

        data = urllib.parse.urlencode({
            "chat_id": chat_id,
            "text": chunk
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

                result = json.loads(
                    response.read().decode()
                )

                if not result.get("ok"):
                    success = False

        except Exception as error:

            log(f"Telegram erreur : {error}")
            success = False

    return success


# ============================================================
# 4. CHARGEMENT DES BOUGIES
# ============================================================

def load_candles():

    if not os.path.exists(CANDLES_FILE):

        raise FileNotFoundError(
            f"Fichier absent : {CANDLES_FILE}"
        )

    df = pd.read_csv(CANDLES_FILE)

    df = normalize_columns(df)

    time_col = find_column(
        df,
        [
            "epoch",
            "timestamp",
            "time",
            "datetime",
            "date"
        ]
    )

    if time_col is None:
        raise ValueError(
            "Timestamp introuvable dans le fichier bougies."
        )

    for col in ["open", "high", "low", "close"]:

        if col not in df.columns:
            raise ValueError(
                f"Colonne manquante : {col}"
            )

        df[col] = pd.to_numeric(
            df[col],
            errors="coerce"
        )

    df["epoch_seconds"] = convert_timestamp(
        df[time_col]
    )

    df = df.dropna(
        subset=[
            "epoch_seconds",
            "open",
            "high",
            "low",
            "close"
        ]
    )

    df = df.sort_values(
        "epoch_seconds"
    )

    df = df.drop_duplicates(
        subset=["epoch_seconds"],
        keep="last"
    )

    df["minute_epoch"] = (
        df["epoch_seconds"] // 60
    ).astype("int64")

    return df.reset_index(drop=True)


# ============================================================
# 5. CHARGEMENT AUTOMATIQUE DES TICKS
# ============================================================

def load_ticks():

    files = glob.glob(
        os.path.join(TICKS_DIR, "*.csv")
    )

    if not files:

        log("Aucun fichier tick trouvé.")

        return None

    frames = []

    log(f"{len(files)} fichiers tick trouvés.")

    for file in files:

        try:

            df = pd.read_csv(
                file,
                sep=None,
                engine="python"
            )

            df = normalize_columns(df)

            time_col = find_column(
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

            price_col = find_column(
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

            # Si aucun dernier prix n'existe,
            # utiliser le milieu bid/ask.
            if price_col is None:

                if "bid" in df.columns and "ask" in df.columns:

                    bid = pd.to_numeric(
                        df["bid"],
                        errors="coerce"
                    )

                    ask = pd.to_numeric(
                        df["ask"],
                        errors="coerce"
                    )

                    price = (bid + ask) / 2

                else:
                    log(
                        f"Format non reconnu : {file}"
                    )
                    continue

            else:

                price = pd.to_numeric(
                    df[price_col],
                    errors="coerce"
                )

                # Si le champ last est vide,
                # utiliser bid/ask lorsque disponibles.
                if (
                    price_col == "last"
                    and "bid" in df.columns
                    and "ask" in df.columns
                ):

                    bid = pd.to_numeric(
                        df["bid"],
                        errors="coerce"
                    )

                    ask = pd.to_numeric(
                        df["ask"],
                        errors="coerce"
                    )

                    midpoint = (bid + ask) / 2

                    price = price.where(
                        price.notna() & (price != 0),
                        midpoint
                    )

            if time_col is None:

                log(
                    f"Temps introuvable : {file}"
                )
                continue

            temp = pd.DataFrame()

            temp["epoch"] = convert_timestamp(
                df[time_col]
            )

            temp["price"] = price

            temp = temp.dropna(
                subset=["epoch", "price"]
            )

            if len(temp):

                frames.append(temp)

                log(
                    f"{os.path.basename(file)} : "
                    f"{len(temp)} ticks"
                )

        except Exception as error:

            log(
                f"Erreur lecture {file} : {error}"
            )

    if not frames:
        return None

    ticks = pd.concat(
        frames,
        ignore_index=True
    )

    ticks = ticks.sort_values(
        "epoch"
    )

    ticks = ticks.drop_duplicates(
        subset=["epoch", "price"]
    )

    ticks["minute_epoch"] = (
        ticks["epoch"] // 60
    ).astype("int64")

    log(
        f"Total ticks exploitables : {len(ticks)}"
    )

    return ticks.reset_index(drop=True)


# ============================================================
# 6. MICRO ANALYSE DES TICKS
# ============================================================

def calculate_tick_features(ticks):

    if ticks is None:
        return None

    t = ticks.copy()

    t["delta"] = t["price"].diff()

    t["abs_delta"] = t["delta"].abs()

    t["up"] = (
        t["delta"] > 0
    ).astype(int)

    t["down"] = (
        t["delta"] < 0
    ).astype(int)

    t["positive"] = t["delta"].clip(
        lower=0
    )

    t["negative"] = -t["delta"].clip(
        upper=0
    )

    grouped = t.groupby(
        "minute_epoch"
    )

    f = grouped.agg(
        tick_count=("price", "count"),
        tick_high=("price", "max"),
        tick_low=("price", "min"),
        tick_first=("price", "first"),
        tick_last=("price", "last"),
        up_count=("up", "sum"),
        down_count=("down", "sum"),
        gross_movement=("abs_delta", "sum"),
        positive_movement=("positive", "sum"),
        negative_movement=("negative", "sum"),
        first_time=("epoch", "min"),
        last_time=("epoch", "max")
    ).reset_index()

    f["tick_range"] = (
        f["tick_high"] - f["tick_low"]
    )

    f["duration"] = (
        f["last_time"] - f["first_time"]
    ).clip(lower=1)

    f["tick_frequency"] = (
        f["tick_count"] / f["duration"]
    )

    f["tick_speed"] = (
        f["gross_movement"] / f["duration"]
    )

    moves = (
        f["up_count"] + f["down_count"]
    ).replace(0, np.nan)

    f["tick_pressure"] = (
        f["up_count"] - f["down_count"]
    ) / moves

    movement = (
        f["positive_movement"] +
        f["negative_movement"]
    ).replace(0, np.nan)

    f["movement_pressure"] = (
        f["positive_movement"] -
        f["negative_movement"]
    ) / movement

    f["movement_per_tick"] = (
        f["gross_movement"] /
        f["tick_count"].replace(0, np.nan)
    )

    f["average_tick_interval"] = (
        f["duration"] /
        (f["tick_count"] - 1).clip(lower=1)
    )

    f["tick_acceleration"] = (
        f["tick_frequency"] /
        f["tick_frequency"].shift(1).replace(0, np.nan)
    )

    f["speed_acceleration"] = (
        f["tick_speed"] /
        f["tick_speed"].shift(1).replace(0, np.nan)
    )

    f["pressure_change"] = (
        f["tick_pressure"] -
        f["tick_pressure"].shift(1)
    )

    f["activity_change"] = (
        f["tick_frequency"] -
        f["tick_frequency"].shift(1)
    )

    return f.replace(
        [np.inf, -np.inf],
        np.nan
    )


# ============================================================
# 7. INDICATEURS MICROSCOPIQUES
# ============================================================

def rsi(close, period):

    delta = close.diff()

    gain = delta.clip(lower=0)
    loss = -delta.clip(upper=0)

    avg_gain = gain.rolling(
        period,
        min_periods=period
    ).mean()

    avg_loss = loss.rolling(
        period,
        min_periods=period
    ).mean()

    rs = avg_gain / avg_loss.replace(
        0,
        np.nan
    )

    value = 100 - (100 / (1 + rs))

    value = value.mask(
        (avg_loss == 0) & (avg_gain > 0),
        100
    )

    value = value.mask(
        (avg_gain == 0) & (avg_loss > 0),
        0
    )

    value = value.mask(
        (avg_gain == 0) & (avg_loss == 0),
        50
    )

    return value


def wma(series, period):

    weights = np.arange(
        1,
        period + 1
    )

    denominator = weights.sum()

    return series.rolling(
        period,
        min_periods=period
    ).apply(
        lambda x: np.dot(x, weights) / denominator,
        raw=True
    )


def hma(series, period):

    half = max(1, period // 2)

    root = max(
        1,
        int(np.sqrt(period))
    )

    return wma(
        2 * wma(series, half) -
        wma(series, period),
        root
    )


def atr(df, period):

    previous_close = df["close"].shift(1)

    tr = pd.concat(
        [
            df["high"] - df["low"],
            (df["high"] - previous_close).abs(),
            (df["low"] - previous_close).abs()
        ],
        axis=1
    ).max(axis=1)

    return tr.rolling(
        period,
        min_periods=period
    ).mean()


def cci(df, period):

    typical = (
        df["high"] +
        df["low"] +
        df["close"]
    ) / 3

    mean = typical.rolling(
        period,
        min_periods=period
    ).mean()

    deviation = typical.rolling(
        period,
        min_periods=period
    ).apply(
        lambda x: np.mean(
            np.abs(x - np.mean(x))
        ),
        raw=True
    )

    return (
        (typical - mean) /
        (0.015 * deviation.replace(0, np.nan))
    )


def stochastic(df, period):

    lowest = df["low"].rolling(
        period,
        min_periods=period
    ).min()

    highest = df["high"].rolling(
        period,
        min_periods=period
    ).max()

    return (
        100 * (df["close"] - lowest) /
        (highest - lowest).replace(0, np.nan)
    )


# ============================================================
# 8. CONSTRUCTION DES INDICATEURS
# ============================================================

def calculate_indicators(df):

    log("Calcul EMA 1 à 50...")

    close = df["close"]

    # EMA
    for p in EMA_PERIODS:

        ema = close.ewm(
            span=p,
            adjust=False
        ).mean()

        df[f"ema_{p}"] = ema

        df[f"ema_distance_{p}"] = (
            close - ema
        ) / ema.replace(0, np.nan)

        df[f"ema_slope_{p}"] = (
            ema - ema.shift(1)
        )

        df[f"ema_acceleration_{p}"] = (
            df[f"ema_slope_{p}"] -
            df[f"ema_slope_{p}"].shift(1)
        )

    # Relations EMA
    log("Calcul des relations EMA...")

    for fast in EMA_COMPARE_PERIODS:

        for slow in EMA_COMPARE_PERIODS:

            if fast >= slow:
                continue

            df[f"ema_spread_{fast}_{slow}"] = (
                df[f"ema_{fast}"] -
                df[f"ema_{slow}"]
            ) / df[f"ema_{slow}"].replace(0, np.nan)

            df[f"ema_cross_{fast}_{slow}"] = (
                df[f"ema_{fast}"] >
                df[f"ema_{slow}"]
            ).astype(float)

    # RSI
    for p in RSI_PERIODS:

        df[f"rsi_{p}"] = rsi(
            close,
            p
        )

    # ATR
    for p in ATR_PERIODS:

        df[f"atr_{p}"] = atr(
            df,
            p
        )

        df[f"atr_ratio_{p}"] = (
            df[f"atr_{p}"] /
            df["candle_range"].rolling(
                20,
                min_periods=5
            ).median().replace(0, np.nan)
        )

    # ROC
    for p in ROC_PERIODS:

        df[f"roc_{p}"] = (
            close / close.shift(p) - 1
        ) * 100

    # Momentum
    for p in MOMENTUM_PERIODS:

        df[f"momentum_{p}"] = (
            close - close.shift(p)
        )

    # WMA
    for p in WMA_PERIODS:

        value = wma(
            close,
            p
        )

        df[f"wma_{p}"] = value

        df[f"wma_distance_{p}"] = (
            close - value
        ) / value.replace(0, np.nan)

    # HMA
    for p in HMA_PERIODS:

        value = hma(
            close,
            p
        )

        df[f"hma_{p}"] = value

        df[f"hma_distance_{p}"] = (
            close - value
        ) / value.replace(0, np.nan)

    # CCI
    for p in CCI_PERIODS:

        df[f"cci_{p}"] = cci(
            df,
            p
        )

    # Stochastic
    for p in STOCH_PERIODS:

        df[f"stoch_{p}"] = stochastic(
            df,
            p
        )

    # Bollinger
    for p in BB_PERIODS:

        middle = close.rolling(
            p,
            min_periods=p
        ).mean()

        std = close.rolling(
            p,
            min_periods=p
        ).std()

        upper = middle + 2 * std
        lower = middle - 2 * std

        df[f"bb_width_{p}"] = (
            upper - lower
        ) / middle.replace(0, np.nan)

        df[f"bb_position_{p}"] = (
            close - lower
        ) / (upper - lower).replace(0, np.nan)

    return df


# ============================================================
# 9. FEATURES DE CANDLE ET DE C1/C2
# ============================================================

def build_features(candles, tick_features):

    df = candles.copy()

    # Amplitude, mèches et position
    # Aucune variable de taille du corps.

    df["candle_range"] = (
        df["high"] - df["low"]
    )

    candle_range = df["candle_range"].replace(
        0,
        np.nan
    )

    df["close_position"] = (
        (df["close"] - df["low"]) /
        candle_range
    )

    df["upper_wick"] = (
        df["high"] -
        df[["open", "close"]].max(axis=1)
    )

    df["lower_wick"] = (
        df[["open", "close"]].min(axis=1) -
        df["low"]
    )

    df["upper_wick_ratio"] = (
        df["upper_wick"] / candle_range
    )

    df["lower_wick_ratio"] = (
        df["lower_wick"] / candle_range
    )

    df["volatility_ratio"] = (
        df["candle_range"] /
        df["candle_range"].rolling(
            SPIKE_LOOKBACK,
            min_periods=20
        ).median().shift(1).replace(0, np.nan)
    )

    # Indicateurs calculés sur l'historique disponible
    df = calculate_indicators(df)

    # Ajouter les ticks
    if tick_features is not None:

        df = df.merge(
            tick_features,
            on="minute_epoch",
            how="left"
        )

    else:

        log(
            "ATTENTION : les variables tick "
            "seront indisponibles."
        )

    # Variables disponibles pour l'analyse
    ignored = {
        "epoch_seconds",
        "minute_epoch",
        "epoch",
        "is_spike",
        "open",
        "high",
        "low",
        "close",
        "upper_wick",
        "lower_wick"
    }

    base_columns = [
        col for col in df.columns
        if col not in ignored
        and pd.api.types.is_numeric_dtype(df[col])
    ]

    # C1 et C2 exclusivement
    for col in base_columns:

        df[f"c1_{col}"] = df[col].shift(1)

        df[f"c2_{col}"] = df[col].shift(2)

    # Relations entre C1 et C2
    for col in base_columns:

        c1 = df[f"c1_{col}"]
        c2 = df[f"c2_{col}"]

        df[f"change_{col}"] = (
            c1 / c2.replace(0, np.nan)
        )

        df[f"diff_{col}"] = (
            c1 - c2
        )

    # Temps depuis le dernier spike
    distances = []

    last_spike = None

    for i in range(len(df)):

        if last_spike is None:
            distances.append(np.nan)
        else:
            distances.append(i - last_spike)

        if i > 0 and df.iloc[i - 1]["is_spike"] == 1:
            last_spike = i - 1

    df["minutes_since_spike"] = distances

    return df


# ============================================================
# 10. IDENTIFICATION DES SPIKES
# ============================================================

def detect_spikes(df):

    previous_median = (
        df["candle_range"]
        .rolling(
            SPIKE_LOOKBACK,
            min_periods=20
        )
        .median()
        .shift(1)
    )

    green = (
        df["close"] > df["open"]
    )

    spike = (
        green &
        (
            df["candle_range"] >=
            previous_median * SPIKE_MULTIPLIER
        )
    )

    df["is_spike"] = (
        spike.fillna(False).astype(int)
    )

    return df


# ============================================================
# 11. PRÉPARATION
# ============================================================

def prepare_dataset():

    candles = load_candles()

    log(
        f"{len(candles)} bougies récupérées."
    )

    candles["candle_range"] = (
        candles["high"] - candles["low"]
    )

    candles = detect_spikes(candles)

    ticks = load_ticks()

    tick_features = calculate_tick_features(
        ticks
    )

    df = build_features(
        candles,
        tick_features
    )

    df = df.replace(
        [np.inf, -np.inf],
        np.nan
    )

    return df.reset_index(drop=True)


# ============================================================
# 12. DÉCOUPAGE CHRONOLOGIQUE
# ============================================================

def split_data(df):

    n = len(df)

    train_end = int(
        n * TRAIN_RATIO
    )

    validation_end = int(
        n * (TRAIN_RATIO + VALIDATION_RATIO)
    )

    train = np.zeros(
        n,
        dtype=bool
    )

    validation = np.zeros(
        n,
        dtype=bool
    )

    test = np.zeros(
        n,
        dtype=bool
    )

    train[:train_end] = True

    validation[
        train_end:validation_end
    ] = True

    test[
        validation_end:
    ] = True

    return train, validation, test


# ============================================================
# 13. STATISTIQUES
# ============================================================

def evaluate(mask, target, splits):

    train, validation, test = splits

    result = {}

    for name, split in [
        ("train", train),
        ("validation", validation),
        ("test", test)
    ]:

        selected = mask & split

        n = int(selected.sum())

        spikes = int(
            target[selected].sum()
        )

        rate = (
            spikes / n
            if n
            else 0
        )

        result[f"{name}_n"] = n

        result[f"{name}_spikes"] = spikes

        result[f"{name}_rate"] = rate

        result[f"{name}_wilson"] = wilson_lower(
            spikes,
            n
        )

    return result


# ============================================================
# 14. CONDITIONS AUTOMATIQUES
# ============================================================

def get_feature_columns(df):

    columns = []

    excluded = [
        "epoch",
        "epoch_seconds",
        "minute_epoch",
        "is_spike",
        "open",
        "high",
        "low",
        "close"
    ]

    for col in df.columns:

        if col in excluded:
            continue

        if not pd.api.types.is_numeric_dtype(df[col]):
            continue

        if col.startswith("c1_"):
            columns.append(col)

        elif col.startswith("c2_"):
            columns.append(col)

        elif col.startswith("change_"):
            columns.append(col)

        elif col.startswith("diff_"):
            columns.append(col)

        elif col == "minutes_since_spike":
            columns.append(col)

    return columns


def generate_conditions(df, columns, train):

    conditions = []

    train_indices = np.where(train)[0]

    for col in columns:

        values = pd.to_numeric(
            df[col],
            errors="coerce"
        )

        training_values = values.iloc[
            train_indices
        ].dropna()

        if len(training_values) < MIN_TRAIN_SAMPLES:
            continue

        thresholds = set()

        for q in QUANTILES:

            value = training_values.quantile(q)

            if np.isfinite(value):

                thresholds.add(
                    round(float(value), 10)
                )

        for threshold in thresholds:

            conditions.append({
                "column": col,
                "operator": ">=",
                "threshold": threshold
            })

            conditions.append({
                "column": col,
                "operator": "<=",
                "threshold": threshold
            })

    return conditions


def make_mask(df, condition):

    values = pd.to_numeric(
        df[condition["column"]],
        errors="coerce"
    )

    if condition["operator"] == ">=":

        return (
            values >= condition["threshold"]
        ).fillna(False).to_numpy()

    return (
        values <= condition["threshold"]
    ).fillna(False).to_numpy()


# ============================================================
# 15. SCORE DE RECHERCHE
# ============================================================

def candidate_score(stats, baseline):

    n = stats["train_n"]

    if n == 0:
        return -1

    lift = (
        stats["train_rate"] /
        baseline
        if baseline > 0
        else 0
    )

    lower = stats["train_wilson"]

    # Privilégier la fiabilité statistique,
    # pas uniquement les pourcentages élevés.
    return (
        lower * 0.65 +
        min(lift, 5) * 0.07 +
        min(n / 1000, 1) * 0.15 +
        min(stats["train_spikes"] / 100, 1) * 0.13
    )


# ============================================================
# 16. RECHERCHE COMBINATOIRE PROGRESSIVE
# ============================================================

def search_engine(df):

    log("DÉBUT DU MOTEUR DE RECHERCHE V3")

    target = df["is_spike"].to_numpy(
        dtype=bool
    )

    splits = split_data(df)

    train, validation, test = splits

    baseline = {
        name: (
            float(target[split].mean())
            if split.sum()
            else 0
        )
        for name, split in [
            ("train", train),
            ("validation", validation),
            ("test", test)
        ]
    }

    log(
        f"Baseline train : "
        f"{baseline['train']*100:.3f}%"
    )

    columns = get_feature_columns(df)

    log(
        f"Variables microscopiques : {len(columns)}"
    )

    conditions = generate_conditions(
        df,
        columns,
        train
    )

    log(
        f"Conditions candidates : {len(conditions)}"
    )

    # Calculer le nombre théorique de combinaisons
    theoretical = sum(
        len(conditions) ** k
        for k in range(1, MAX_DEPTH + 1)
    )

    log(
        "Espace théorique brut : "
        f"{theoretical:,} combinaisons"
    )

    # Calcul des masques individuels
    singles = []

    for condition in conditions:

        mask = make_mask(
            df,
            condition
        )

        stats = evaluate(
            mask,
            target,
            splits
        )

        if (
            stats["train_n"] < MIN_TRAIN_SAMPLES
            or
            stats["train_spikes"] < MIN_TRAIN_SPIKES
        ):
            continue

        score = candidate_score(
            stats,
            baseline["train"]
        )

        singles.append({
            "conditions": [condition],
            "mask": mask,
            "score": score,
            "stats": stats
        })

    singles.sort(
        key=lambda x: x["score"],
        reverse=True
    )

    singles = singles[
        :MAX_SINGLE_CONDITIONS
    ]

    log(
        f"Conditions individuelles retenues : "
        f"{len(singles)}"
    )

    results = []

    seen = set()

    # Ajouter V1
    v1 = (
        (df["c1_rsi_4"] >= 89) &
        (df["c1_close_position"] >= 0.8)
    ).fillna(False).to_numpy()

    v1_stats = evaluate(
        v1,
        target,
        splits
    )

    results.append({
        "version": "V1_REFERENCE",
        "depth": 2,
        "conditions": (
            "c1_rsi_4>=89 AND "
            "c1_close_position>=0.8"
        ),
        **v1_stats
    })

    # Ajouter V2
    v2 = (
        (df["c1_rsi_4"] >= 89) &
        (df["c1_close_position"] >= 0.8) &
        (df["c1_rsi_5"] >= 89)
    ).fillna(False).to_numpy()

    v2_stats = evaluate(
        v2,
        target,
        splits
    )

    results.append({
        "version": "V2_REFERENCE",
        "depth": 3,
        "conditions": (
            "V1 AND c1_rsi_5>=89"
        ),
        **v2_stats
    })

    # Recherche progressive V3
    beam = singles[:BEAM_WIDTH]

    for depth in range(1, MAX_DEPTH + 1):

        log(
            f"Recherche profondeur {depth}"
        )

        next_candidates = []

        expansions = 0

        for candidate in beam:

            if len(candidate["conditions"]) != depth:
                continue

            for single in singles:

                if expansions >= MAX_EXPANSIONS_PER_DEPTH:
                    break

                # Éviter de combiner une condition avec elle-même
                if single["conditions"][0] in candidate["conditions"]:
                    continue

                new_conditions = (
                    candidate["conditions"] +
                    single["conditions"]
                )

                # Éviter les combinaisons dupliquées
                condition_keys = [
                    (
                        c["column"],
                        c["operator"],
                        c["threshold"]
                    )
                    for c in new_conditions
                ]

                if len(set(condition_keys)) != len(condition_keys):
                    continue

                mask = (
                    candidate["mask"] &
                    single["mask"]
                )

                key = mask_hash(mask)

                if key in seen:
                    continue

                seen.add(key)

                expansions += 1

                stats = evaluate(
                    mask,
                    target,
                    splits
                )

                if (
                    stats["train_n"] < MIN_TRAIN_SAMPLES
                    or
                    stats["train_spikes"] < MIN_TRAIN_SPIKES
                ):
                    continue

                score = candidate_score(
                    stats,
                    baseline["train"]
                )

                description = " AND ".join(
                    f"{c['column']}"
                    f"{c['operator']}"
                    f"{c['threshold']}"
                    for c in new_conditions
                )

                results.append({
                    "version": VERSION,
                    "depth": depth + 1,
                    "conditions": description,
                    "train_score": score,
                    **stats
                })

                next_candidates.append({
                    "conditions": new_conditions,
                    "mask": mask,
                    "score": score,
                    "stats": stats
                })

            if expansions >= MAX_EXPANSIONS_PER_DEPTH:
                break

        log(
            f"Profondeur {depth} : "
            f"{expansions} extensions examinées."
        )

        if not next_candidates:
            break

        next_candidates.sort(
            key=lambda x: x["score"],
            reverse=True
        )

        beam = next_candidates[
            :BEAM_WIDTH
        ]

    result_df = pd.DataFrame(results)

    if len(result_df):

        result_df = result_df.sort_values(
            [
                "train_score",
                "train_spikes"
            ],
            ascending=False
        )

    return result_df, baseline, theoretical, len(seen)


# ============================================================
# 17. SAUVEGARDE HISTORIQUE
# ============================================================

def save_results(
    df,
    results,
    baseline,
    theoretical,
    tested
):

    os.makedirs(
        RESULTS_DIR,
        exist_ok=True
    )

    timestamp = datetime.now(
        timezone.utc
    ).strftime("%Y%m%d_%H%M%S")

    run_dir = os.path.join(
        RESULTS_DIR,
        f"V3_{timestamp}"
    )

    suffix = 1

    while os.path.exists(run_dir):

        run_dir = os.path.join(
            RESULTS_DIR,
            f"V3_{timestamp}_{suffix}"
        )

        suffix += 1

    os.makedirs(
        run_dir,
        exist_ok=False
    )

    # Données et caractéristiques
    df.to_csv(
        os.path.join(
            run_dir,
            "features.csv"
        ),
        index=False
    )

    # Toutes les configurations
    results.to_csv(
        os.path.join(
            run_dir,
            "all_strategies.csv"
        ),
        index=False
    )

    # TOP 100
    results.head(100).to_csv(
        os.path.join(
            run_dir,
            "top100.csv"
        ),
        index=False
    )

    report = {
        "version": VERSION,
        "date_utc": timestamp,
        "candles": len(df),
        "spikes": int(df["is_spike"].sum()),
        "global_rate": float(df["is_spike"].mean()),
        "theoretical_combinations": int(theoretical),
        "tested_unique_masks": int(tested),
        "strategies_retained": len(results),
        "baseline": baseline
    }

    with open(
        os.path.join(
            run_dir,
            "report.json"
        ),
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            report,
            f,
            indent=4,
            ensure_ascii=False
        )

    # Registre cumulatif : ajout uniquement
    registry_row = pd.DataFrame([
        {
            "date_utc": timestamp,
            "version": VERSION,
            "candles": len(df),
            "spikes": int(df["is_spike"].sum()),
            "tested_masks": tested,
            "strategies": len(results),
            "baseline_train": baseline["train"],
            "baseline_validation": baseline["validation"],
            "baseline_test": baseline["test"],
            "result_folder": run_dir
        }
    ])

    if os.path.exists(REGISTRY_FILE):

        registry_row.to_csv(
            REGISTRY_FILE,
            mode="a",
            header=False,
            index=False
        )

    else:

        registry_row.to_csv(
            REGISTRY_FILE,
            index=False
        )

    log(
        f"Résultats enregistrés : {run_dir}"
    )

    return run_dir


# ============================================================
# 18. RAPPORT TELEGRAM
# ============================================================

def build_telegram_report(
    df,
    results,
    baseline,
    theoretical,
    tested,
    run_dir
):

    message = []

    message.append(
        "📊 BOOM1000 - MICRO SPIKE DISCOVERY V3"
    )

    message.append("")

    message.append(
        "🕒 " +
        datetime.now(timezone.utc).strftime(
            "%Y-%m-%d %H:%M UTC"
        )
    )

    message.append("")

    message.append(
        f"🕯 Bougies : {len(df)}"
    )

    message.append(
        f"💥 Spikes : {int(df['is_spike'].sum())}"
    )

    message.append(
        f"📈 Taux global : "
        f"{df['is_spike'].mean()*100:.2f}%"
    )

    message.append("")

    message.append(
        f"🧮 Combinaisons théoriques : "
        f"{theoretical:,}"
    )

    message.append(
        f"🔬 Masques uniques testés : {tested:,}"
    )

    message.append(
        f"🏆 Configurations retenues : {len(results)}"
    )

    message.append("")

    message.append(
        "BASELINE"
    )

    for name in [
        "train",
        "validation",
        "test"
    ]:

        message.append(
            f"{name} : {baseline[name]*100:.2f}%"
        )

    message.append("")

    message.append(
        "🏆 TOP 5 CONFIGURATIONS"
    )

    for _, row in results.head(5).iterrows():

        message.append("")

        message.append(
            f"Version : {row.get('version')}"
        )

        message.append(
            f"Conditions : {str(row.get('conditions'))[:180]}"
        )

        message.append(
            f"Train : {row.get('train_rate', 0)*100:.2f}% "
            f"({row.get('train_spikes', 0)}/"
            f"{row.get('train_n', 0)})"
        )

        message.append(
            f"Validation : "
            f"{row.get('validation_rate', 0)*100:.2f}% "
            f"({row.get('validation_spikes', 0)}/"
            f"{row.get('validation_n', 0)})"
        )

        message.append(
            f"Test : {row.get('test_rate', 0)*100:.2f}% "
            f"({row.get('test_spikes', 0)}/"
            f"{row.get('test_n', 0)})"
        )

    message.append("")

    message.append(
        f"📁 Résultats : {run_dir}"
    )

    message.append(
        "V1 et V2 conservées."
    )

    return "\n".join(message)


# ============================================================
# 19. MAIN
# ============================================================

def main():

    start = time.time()

    log("DÉMARRAGE BOOM1000 V3")

    df = prepare_dataset()

    if len(df) < 300:

        raise ValueError(
            "Pas assez de bougies pour une analyse fiable."
        )

    results, baseline, theoretical, tested = (
        search_engine(df)
    )

    run_dir = save_results(
        df,
        results,
        baseline,
        theoretical,
        tested
    )

    message = build_telegram_report(
        df,
        results,
        baseline,
        theoretical,
        tested,
        run_dir
    )

    send_telegram(message)

    elapsed = time.time() - start

    log(
        f"Durée : {elapsed:.1f} secondes"
    )

    log("ANALYSE TERMINÉE")


if __name__ == "__main__":

    try:

        main()

    except Exception as error:

        log(f"ERREUR : {error}")

        send_telegram(
            "🚨 BOOM1000 V3 - ERREUR\n\n"
            + str(error)
        )

        raise