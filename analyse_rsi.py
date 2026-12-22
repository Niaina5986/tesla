import os
import glob
import json
import hashlib
import itertools
import warnings
from datetime import datetime, timezone

import numpy as np
import pandas as pd

warnings.filterwarnings("ignore")

# ============================================================
# CONFIGURATION
# ============================================================

BASE_DIR = "data"
TICKS_DIR = os.path.join(BASE_DIR, "ticks")
CANDLES_FILE = os.path.join(BASE_DIR, "boom1000_candles.csv")

RESULTS_DIR = "results"

# Définition du spike :
# Bougie verte dont l'amplitude High-Low dépasse
# 2.5 fois la médiane des amplitudes précédentes.
SPIKE_MULTIPLIER = 2.5
SPIKE_LOOKBACK = 60

# Recherche statistique
MIN_TRAIN_SAMPLES = 50
MIN_TRAIN_SPIKES = 5

TRAIN_RATIO = 0.60
VALIDATION_RATIO = 0.20

# Nombre de configurations conservées pour les combinaisons
TOP_SINGLE = 45
TOP_TRIPLE = 18

# Quantiles testés automatiquement
QUANTILES_HIGH = [0.50, 0.60, 0.70, 0.80, 0.90]
QUANTILES_LOW = [0.10, 0.20, 0.30, 0.40, 0.50]

# ============================================================
# OUTILS
# ============================================================

def log(message):
    print(f"[{datetime.now().strftime('%H:%M:%S')}] {message}")


def normalize_columns(df):
    df.columns = [
        str(c).strip().lower().replace(" ", "_")
        for c in df.columns
    ]
    return df


def find_column(df, possibilities):
    for name in possibilities:
        if name in df.columns:
            return name
    return None


def to_epoch(series):
    """
    Convertit les timestamps en secondes Unix.
    Accepte secondes, millisecondes et dates texte.
    """

    numeric = pd.to_numeric(series, errors="coerce")

    if numeric.notna().mean() > 0.80:
        median = numeric.dropna().median()

        if median > 1e12:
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
        return 0

    z = 1.96
    p = successes / total

    denominator = 1 + z*z/total

    center = p + z*z/(2*total)

    margin = z * np.sqrt(
        (p*(1-p) + z*z/(4*total))/total
    )

    return max(0, (center-margin)/denominator)


def safe_ratio(a, b):
    if pd.isna(a) or pd.isna(b) or b == 0:
        return np.nan

    return a / b


# ============================================================
# CHARGEMENT DES BOUGIES
# ============================================================

def load_candles():

    if not os.path.exists(CANDLES_FILE):
        raise FileNotFoundError(
            f"Fichier introuvable : {CANDLES_FILE}"
        )

    df = pd.read_csv(CANDLES_FILE)
    df = normalize_columns(df)

    time_col = find_column(
        df,
        ["epoch", "timestamp", "time", "datetime", "date"]
    )

    if time_col is None:
        raise ValueError(
            "Colonne temporelle introuvable dans les bougies."
        )

    required = ["open", "high", "low", "close"]

    for col in required:
        if col not in df.columns:
            raise ValueError(
                f"Colonne {col} introuvable dans les bougies."
            )

    df["epoch_seconds"] = to_epoch(df[time_col])

    for col in required:
        df[col] = pd.to_numeric(
            df[col],
            errors="coerce"
        )

    df = df.dropna(
        subset=["epoch_seconds"] + required
    )

    df = df.sort_values("epoch_seconds")

    df = df.drop_duplicates(
        subset=["epoch_seconds"],
        keep="last"
    )

    df["minute_epoch"] = (
        df["epoch_seconds"] // 60
    ).astype("int64")

    return df.reset_index(drop=True)


# ============================================================
# CHARGEMENT AUTOMATIQUE DES TICKS
# ============================================================

def load_ticks():

    files = glob.glob(
        os.path.join(TICKS_DIR, "*.csv")
    )

    if not files:
        log("Aucun fichier tick trouvé.")
        return None

    log(f"{len(files)} fichier(s) tick détecté(s).")

    frames = []

    time_names = [
        "epoch",
        "timestamp",
        "time",
        "datetime",
        "date"
    ]

    price_names = [
        "price",
        "quote",
        "rate",
        "bid",
        "close",
        "tick"
    ]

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
                time_names
            )

            price_col = find_column(
                df,
                price_names
            )

            if time_col is None or price_col is None:
                log(
                    f"Fichier ignoré : {os.path.basename(file)} "
                    "- colonnes temps/prix non reconnues."
                )
                continue

            temp = pd.DataFrame()

            temp["epoch"] = to_epoch(
                df[time_col]
            )

            temp["price"] = pd.to_numeric(
                df[price_col],
                errors="coerce"
            )

            temp = temp.dropna(
                subset=["epoch", "price"]
            )

            if len(temp):
                frames.append(temp)

                log(
                    f"{os.path.basename(file)} : "
                    f"{len(temp)} ticks"
                )

        except Exception as e:

            log(
                f"Erreur fichier {file} : {e}"
            )

    if not frames:
        log("Aucun tick exploitable.")
        return None

    ticks = pd.concat(
        frames,
        ignore_index=True
    )

    ticks = ticks.sort_values("epoch")

    ticks = ticks.drop_duplicates(
        subset=["epoch", "price"]
    )

    ticks["minute_epoch"] = (
        ticks["epoch"] // 60
    ).astype("int64")

    ticks = ticks.reset_index(drop=True)

    log(f"Total ticks récupérés : {len(ticks)}")

    return ticks


# ============================================================
# ANALYSE MICROSTRUCTURE DES TICKS
# ============================================================

def calculate_tick_features(ticks):

    if ticks is None:
        return None

    log("Calcul des caractéristiques des ticks...")

    t = ticks.copy()

    # Variation entre deux ticks consécutifs
    t["delta"] = t["price"].diff()

    # Nombre de mouvements
    t["up"] = (t["delta"] > 0).astype(int)
    t["down"] = (t["delta"] < 0).astype(int)

    # Mouvement absolu
    t["abs_delta"] = t["delta"].abs()

    # Mouvement positif et négatif
    t["positive_delta"] = t["delta"].clip(lower=0)
    t["negative_delta"] = -t["delta"].clip(upper=0)

    grouped = t.groupby("minute_epoch")

    features = grouped.agg(
        tick_count=("price", "count"),
        tick_high=("price", "max"),
        tick_low=("price", "min"),
        tick_first=("price", "first"),
        tick_last=("price", "last"),
        up_count=("up", "sum"),
        down_count=("down", "sum"),
        gross_movement=("abs_delta", "sum"),
        positive_movement=("positive_delta", "sum"),
        negative_movement=("negative_delta", "sum"),
        first_time=("epoch", "min"),
        last_time=("epoch", "max")
    ).reset_index()

    features["tick_range"] = (
        features["tick_high"] -
        features["tick_low"]
    )

    features["tick_duration"] = (
        features["last_time"] -
        features["first_time"]
    ).clip(lower=1)

    # Activité
    features["tick_frequency"] = (
        features["tick_count"] /
        features["tick_duration"]
    )

    # Rapidité des mouvements
    features["tick_speed"] = (
        features["gross_movement"] /
        features["tick_duration"]
    )

    # Pression directionnelle
    total_moves = (
        features["up_count"] +
        features["down_count"]
    ).replace(0, np.nan)

    features["tick_pressure"] = (
        features["up_count"] -
        features["down_count"]
    ) / total_moves

    total_movement = (
        features["positive_movement"] +
        features["negative_movement"]
    ).replace(0, np.nan)

    features["movement_pressure"] = (
        features["positive_movement"] -
        features["negative_movement"]
    ) / total_movement

    # Intensité
    features["movement_per_tick"] = (
        features["gross_movement"] /
        features["tick_count"].replace(0, np.nan)
    )

    # Intervalle moyen entre les ticks
    features["average_tick_interval"] = (
        features["tick_duration"] /
        (features["tick_count"] - 1).clip(lower=1)
    )

    # Accélération de l'activité
    features = features.sort_values("minute_epoch")

    features["tick_acceleration"] = (
        features["tick_frequency"] /
        features["tick_frequency"].shift(1).replace(0, np.nan)
    )

    features["speed_acceleration"] = (
        features["tick_speed"] /
        features["tick_speed"].shift(1).replace(0, np.nan)
    )

    features = features.replace(
        [np.inf, -np.inf],
        np.nan
    )

    return features


# ============================================================
# RSI 1 À 5
# ============================================================

def calculate_rsi(close, period):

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


# ============================================================
# CONSTRUCTION DES VARIABLES
# ============================================================

def build_features(candles, tick_features):

    log("Construction des variables...")

    df = candles.copy()

    # Amplitude High-Low
    df["candle_range"] = (
        df["high"] - df["low"]
    )

    # Position de clôture dans la bougie
    candle_range = df["candle_range"].replace(
        0,
        np.nan
    )

    df["close_position"] = (
        (df["close"] - df["low"]) /
        candle_range
    )

    # Mèches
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

    # Volatilité par rapport à l'historique précédent
    previous_median = (
        df["candle_range"]
        .rolling(
            SPIKE_LOOKBACK,
            min_periods=20
        )
        .median()
        .shift(1)
    )

    df["volatility_ratio"] = (
        df["candle_range"] /
        previous_median.replace(0, np.nan)
    )

    # RSI uniquement de 1 à 5
    for period in range(1, 6):

        df[f"rsi_{period}"] = calculate_rsi(
            df["close"],
            period
        )

    # Ajouter les caractéristiques des ticks
    if tick_features is not None:

        df = df.merge(
            tick_features,
            on="minute_epoch",
            how="left"
        )

    else:

        log(
            "ATTENTION : analyse des ticks impossible. "
            "Les variables tick ne seront pas utilisées."
        )

    tick_columns = [
        "tick_count",
        "tick_range",
        "tick_frequency",
        "tick_speed",
        "tick_pressure",
        "movement_pressure",
        "gross_movement",
        "movement_per_tick",
        "average_tick_interval",
        "tick_acceleration",
        "speed_acceleration"
    ]

    for col in tick_columns:

        if col not in df.columns:
            df[col] = np.nan

    # Les variables de c1 et c2 uniquement
    base_features = [
        "candle_range",
        "close_position",
        "upper_wick_ratio",
        "lower_wick_ratio",
        "volatility_ratio"
    ]

    base_features += [
        f"rsi_{p}" for p in range(1, 6)
    ]

    base_features += tick_columns

    for col in base_features:

        df[f"c1_{col}"] = df[col].shift(1)
        df[f"c2_{col}"] = df[col].shift(2)

    # Comparaisons entre c1 et c2
    comparative_features = [
        "tick_count",
        "tick_frequency",
        "tick_speed",
        "tick_range",
        "gross_movement",
        "tick_pressure",
        "movement_pressure",
        "volatility_ratio",
        "candle_range"
    ]

    for col in comparative_features:

        df[f"change_{col}"] = (
            df[f"c1_{col}"] /
            df[f"c2_{col}"].replace(0, np.nan)
        )

        df[f"diff_{col}"] = (
            df[f"c1_{col}"] -
            df[f"c2_{col}"]
        )

    # Temps depuis le dernier spike
    # Le compteur est calculé uniquement à partir du passé.
    last_spike = None
    distances = []

    for i in range(len(df)):

        if last_spike is None:
            distances.append(np.nan)
        else:
            distances.append(i - last_spike)

        if i > 0:
            # Le spike précédent est déterminé à partir
            # de la bougie déjà terminée.
            if bool(df.iloc[i - 1]["is_spike"]):
                last_spike = i - 1

    df["minutes_since_spike"] = distances

    # Les données c1 et c2 sont maintenant prêtes.
    return df


# ============================================================
# IDENTIFICATION DES SPIKES
# ============================================================

def detect_spikes(df):

    log("Identification des spikes verts...")

    previous_median = (
        df["candle_range"]
        .rolling(
            SPIKE_LOOKBACK,
            min_periods=20
        )
        .median()
        .shift(1)
    )

    # Bougie verte + amplitude importante.
    # Le corps n'est jamais utilisé comme variable.
    green = df["close"] > df["open"]

    spike = (
        green &
        (df["candle_range"] >=
         previous_median * SPIKE_MULTIPLIER)
    )

    df["is_spike"] = spike.fillna(False).astype(int)

    return df


# ============================================================
# PRÉPARATION DES DONNÉES
# ============================================================

def prepare_dataset():

    candles = load_candles()

    ticks = load_ticks()

    tick_features = calculate_tick_features(
        ticks
    )

    # Détection des spikes avant calcul du compteur
    candles["candle_range"] = (
        candles["high"] - candles["low"]
    )

    candles = detect_spikes(candles)

    df = build_features(
        candles,
        tick_features
    )

    # Exclure les premières lignes incomplètes
    df = df.replace(
        [np.inf, -np.inf],
        np.nan
    )

    df = df.sort_values(
        "epoch_seconds"
    ).reset_index(drop=True)

    return df


# ============================================================
# VARIABLES UTILISABLES
# ============================================================

def get_feature_columns(df):

    excluded = {
        "epoch",
        "epoch_seconds",
        "minute_epoch",
        "open",
        "high",
        "low",
        "close",
        "is_spike",
        "first_time",
        "last_time",
        "tick_high",
        "tick_low",
        "tick_first",
        "tick_last"
    }

    columns = []

    for col in df.columns:

        if col in excluded:
            continue

        if not (
            col.startswith("c1_") or
            col.startswith("c2_") or
            col.startswith("change_") or
            col.startswith("diff_") or
            col == "minutes_since_spike"
        ):
            continue

        if pd.api.types.is_numeric_dtype(df[col]):

            if df[col].notna().sum() >= 100:
                columns.append(col)

    return columns


# ============================================================
# DÉCOUPAGE CHRONOLOGIQUE
# ============================================================

def chronological_split(df):

    n = len(df)

    train_end = int(n * TRAIN_RATIO)

    validation_end = int(
        n * (TRAIN_RATIO + VALIDATION_RATIO)
    )

    train = np.zeros(n, dtype=bool)
    validation = np.zeros(n, dtype=bool)
    test = np.zeros(n, dtype=bool)

    train[:train_end] = True

    validation[
        train_end:validation_end
    ] = True

    test[validation_end:] = True

    return train, validation, test


# ============================================================
# ÉVALUATION STATISTIQUE
# ============================================================

def evaluate_mask(
    mask,
    target,
    train_mask,
    validation_mask,
    test_mask
):

    result = {}

    for name, split in [
        ("train", train_mask),
        ("validation", validation_mask),
        ("test", test_mask)
    ]:

        selected = mask & split

        total = int(selected.sum())

        spikes = int(
            target[selected].sum()
        )

        rate = (
            spikes / total
            if total > 0
            else 0
        )

        result[f"{name}_n"] = total
        result[f"{name}_spikes"] = spikes
        result[f"{name}_rate"] = rate

        result[f"{name}_wilson"] = wilson_lower(
            spikes,
            total
        )

    return result


# ============================================================
# GÉNÉRATION DES CONDITIONS
# ============================================================

def generate_conditions(df, columns):

    conditions = []

    for col in columns:

        values = pd.to_numeric(
            df[col],
            errors="coerce"
        ).dropna()

        if len(values) < MIN_TRAIN_SAMPLES:
            continue

        # Seuils calculés à partir de la partie
        # historique d'entraînement uniquement.
        train_end = int(
            len(df) * TRAIN_RATIO
        )

        train_values = pd.to_numeric(
            df[col].iloc[:train_end],
            errors="coerce"
        ).dropna()

        if len(train_values) < MIN_TRAIN_SAMPLES:
            continue

        thresholds = set()

        for q in QUANTILES_HIGH + QUANTILES_LOW:

            value = train_values.quantile(q)

            if np.isfinite(value):
                thresholds.add(round(float(value), 8))

        for threshold in sorted(thresholds):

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


def condition_mask(df, condition):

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
# RECHERCHE DES CONFIGURATIONS
# ============================================================

def search_strategies(df):

    log("Début de la recherche automatique...")

    columns = get_feature_columns(df)

    log(
        f"{len(columns)} variables disponibles."
    )

    conditions = generate_conditions(
        df,
        columns
    )

    log(
        f"{len(conditions)} conditions individuelles."
    )

    target = df["is_spike"].to_numpy(dtype=bool)

    train_mask, validation_mask, test_mask = (
        chronological_split(df)
    )

    baseline = {}

    for name, split in [
        ("train", train_mask),
        ("validation", validation_mask),
        ("test", test_mask)
    ]:

        n = int(split.sum())

        spikes = int(
            target[split].sum()
        )

        baseline[name] = (
            spikes / n if n else 0
        )

    log(
        f"Baseline train : {baseline['train']*100:.2f}%"
    )

    log(
        f"Baseline validation : "
        f"{baseline['validation']*100:.2f}%"
    )

    results = []

    seen_masks = set()

    single_candidates = []

    # --------------------------------------------------------
    # TEST V1 HISTORIQUE
    # --------------------------------------------------------

    v1_mask = (
        (df["c1_rsi_4"] >= 89) &
        (df["c1_close_position"] >= 0.8)
    ).fillna(False).to_numpy()

    v1_stats = evaluate_mask(
        v1_mask,
        target,
        train_mask,
        validation_mask,
        test_mask
    )

    v1_result = {
        "strategy": "V1_REFERENCE",
        "conditions": (
            "c1_rsi_4>=89 AND "
            "c1_close_position>=0.8"
        ),
        **v1_stats
    }

    results.append(v1_result)

    log("V1 conservée comme référence.")

    # --------------------------------------------------------
    # TEST DES CONDITIONS INDIVIDUELLES
    # --------------------------------------------------------

    for index, condition in enumerate(conditions):

        mask = condition_mask(
            df,
            condition
        )

        stats = evaluate_mask(
            mask,
            target,
            train_mask,
            validation_mask,
            test_mask
        )

        if (
            stats["train_n"] < MIN_TRAIN_SAMPLES or
            stats["train_spikes"] < MIN_TRAIN_SPIKES
        ):
            continue

        train_rate = stats["train_rate"]

        lift = (
            train_rate / baseline["train"]
            if baseline["train"] > 0
            else 0
        )

        label = (
            f"{condition['column']} "
            f"{condition['operator']} "
            f"{condition['threshold']}"
        )

        result = {
            "strategy": "SINGLE",
            "conditions": label,
            "train_lift": lift,
            **stats
        }

        results.append(result)

        single_candidates.append({
            "condition": condition,
            "mask": mask,
            "lift": lift,
            "train_n": stats["train_n"],
            "train_spikes": stats["train_spikes"]
        })

        if index % 100 == 0:
            log(
                f"Conditions testées : {index}/{len(conditions)}"
            )

    single_candidates.sort(
        key=lambda x: (
            x["lift"],
            x["train_spikes"]
        ),
        reverse=True
    )

    # --------------------------------------------------------
    # RECHERCHE DES COMBINAISONS DE 2 CONDITIONS
    # --------------------------------------------------------

    top_single = single_candidates[
        :TOP_SINGLE
    ]

    log(
        f"Recherche des combinaisons de 2 "
        f"parmi {len(top_single)} conditions."
    )

    for a, b in itertools.combinations(
        top_single,
        2
    ):

        mask = a["mask"] & b["mask"]

        key = hashlib.md5(
            np.packbits(mask).tobytes()
        ).hexdigest()

        if key in seen_masks:
            continue

        seen_masks.add(key)

        stats = evaluate_mask(
            mask,
            target,
            train_mask,
            validation_mask,
            test_mask
        )

        if (
            stats["train_n"] < MIN_TRAIN_SAMPLES or
            stats["train_spikes"] < MIN_TRAIN_SPIKES
        ):
            continue

        lift = (
            stats["train_rate"] /
            baseline["train"]
            if baseline["train"] > 0
            else 0
        )

        results.append({
            "strategy": "PAIR",
            "conditions": (
                f"{a['condition']['column']} "
                f"{a['condition']['operator']} "
                f"{a['condition']['threshold']} AND "
                f"{b['condition']['column']} "
                f"{b['condition']['operator']} "
                f"{b['condition']['threshold']}"
            ),
            "train_lift": lift,
            **stats
        })

    # --------------------------------------------------------
    # RECHERCHE DES COMBINAISONS DE 3 CONDITIONS
    # --------------------------------------------------------

    top_triple = single_candidates[
        :TOP_TRIPLE
    ]

    log(
        f"Recherche des combinaisons de 3 "
        f"parmi {len(top_triple)} conditions."
    )

    for a, b, c in itertools.combinations(
        top_triple,
        3
    ):

        mask = (
            a["mask"] &
            b["mask"] &
            c["mask"]
        )

        key = hashlib.md5(
            np.packbits(mask).tobytes()
        ).hexdigest()

        if key in seen_masks:
            continue

        seen_masks.add(key)

        stats = evaluate_mask(
            mask,
            target,
            train_mask,
            validation_mask,
            test_mask
        )

        if (
            stats["train_n"] < MIN_TRAIN_SAMPLES or
            stats["train_spikes"] < MIN_TRAIN_SPIKES
        ):
            continue

        lift = (
            stats["train_rate"] /
            baseline["train"]
            if baseline["train"] > 0
            else 0
        )

        results.append({
            "strategy": "TRIPLE",
            "conditions": (
                f"{a['condition']['column']} "
                f"{a['condition']['operator']} "
                f"{a['condition']['threshold']} AND "
                f"{b['condition']['column']} "
                f"{b['condition']['operator']} "
                f"{b['condition']['threshold']} AND "
                f"{c['condition']['column']} "
                f"{c['condition']['operator']} "
                f"{c['condition']['threshold']}"
            ),
            "train_lift": lift,
            **stats
        })

    result_df = pd.DataFrame(results)

    if len(result_df):

        result_df = result_df.sort_values(
            ["train_lift", "train_spikes"],
            ascending=False
        )

    return result_df, baseline


# ============================================================
# SAUVEGARDE SANS ÉCRASEMENT
# ============================================================

def save_results(df, results, baseline):

    timestamp = datetime.now(
        timezone.utc
    ).strftime("%Y%m%d_%H%M%S")

    run_dir = os.path.join(
        RESULTS_DIR,
        f"run_{timestamp}"
    )

    # Sécurité : aucun dossier existant écrasé
    suffix = 1

    original_dir = run_dir

    while os.path.exists(run_dir):

        run_dir = (
            original_dir +
            f"_{suffix}"
        )

        suffix += 1

    os.makedirs(
        run_dir,
        exist_ok=False
    )

    # Toutes les données analysées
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

    # Top 100
    results.head(100).to_csv(
        os.path.join(
            run_dir,
            "top100.csv"
        ),
        index=False
    )

    report = {
        "date_utc": timestamp,
        "candles": len(df),
        "spikes": int(df["is_spike"].sum()),
        "global_rate": float(df["is_spike"].mean()),
        "spike_multiplier": SPIKE_MULTIPLIER,
        "baseline": baseline,
        "tested_strategies": len(results),
        "versions": [
            "V1_REFERENCE",
            "SINGLE",
            "PAIR",
            "TRIPLE"
        ]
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

    log(
        f"Résultats sauvegardés dans : {run_dir}"
    )

    return run_dir


# ============================================================
# RAPPORT FINAL
# ============================================================

def print_report(df, results, baseline):

    print("\n")
    print("=" * 65)
    print("       ANALYSE BOOM1000 - AVANT SPIKE")
    print("=" * 65)

    print(
        f"Nombre de bougies : {len(df)}"
    )

    print(
        f"Nombre de spikes : {int(df['is_spike'].sum())}"
    )

    print(
        f"Taux global : {df['is_spike'].mean()*100:.4f}%"
    )

    print("-" * 65)

    print(
        f"Baseline train : {baseline['train']*100:.2f}%"
    )

    print(
        f"Baseline validation : "
        f"{baseline['validation']*100:.2f}%"
    )

    print(
        f"Baseline test : {baseline['test']*100:.2f}%"
    )

    print("-" * 65)

    print(
        f"Configurations retenues : {len(results)}"
    )

    if len(results):

        print("\nTOP 20 CONFIGURATIONS\n")

        display_columns = [
            "strategy",
            "conditions",
            "train_n",
            "train_spikes",
            "train_rate",
            "validation_n",
            "validation_spikes",
            "validation_rate",
            "test_n",
            "test_spikes",
            "test_rate",
            "train_lift"
        ]

        available = [
            c for c in display_columns
            if c in results.columns
        ]

        top = results.head(20)[available]

        for _, row in top.iterrows():

            print("-" * 65)

            print(
                "Type :",
                row.get("strategy")
            )

            print(
                "Condition :",
                row.get("conditions")
            )

            print(
                "Train :",
                row.get("train_spikes"),
                "/",
                row.get("train_n"),
                f"({row.get('train_rate', 0)*100:.2f}%)"
            )

            print(
                "Validation :",
                row.get("validation_spikes"),
                "/",
                row.get("validation_n"),
                f"({row.get('validation_rate', 0)*100:.2f}%)"
            )

            print(
                "Test :",
                row.get("test_spikes"),
                "/",
                row.get("test_n"),
                f"({row.get('test_rate', 0)*100:.2f}%)"
            )

            print(
                "Gain train :",
                f"{row.get('train_lift', 0):.2f}x"
            )

    print("\n")
    print("=" * 65)
    print("ANALYSE TERMINÉE")
    print("=" * 65)


# ============================================================
# MAIN
# ============================================================

def main():

    print("\n")
    print("BOOM1000 - RECHERCHE AUTOMATIQUE")
    print("Analyse des deux bougies avant le spike")
    print("RSI 1 à 5 | Ticks | Pression | Vitesse")
    print("=" * 65)

    df = prepare_dataset()

    if len(df) < 300:
        raise ValueError(
            "Pas assez de bougies pour une analyse fiable."
        )

    results, baseline = search_strategies(df)

    print_report(
        df,
        results,
        baseline
    )

    save_results(
        df,
        results,
        baseline
    )


if __name__ == "__main__":

    try:
        main()

    except Exception as error:

        print("\nERREUR :", error)

        raise