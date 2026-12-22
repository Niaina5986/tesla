import os
import json
import urllib.request
import urllib.parse
from pathlib import Path

import numpy as np
import pandas as pd


# ==========================================================
# CONFIGURATION
# ==========================================================

CSV_FILE = "data/BOOM1000_M1.csv"
OUTPUT_DIR = Path("data/analysis")

PRE_MINUTES = 30
AFTER_MINUTES = 15

SPIKE_LOOKBACK = 10080       # 7 jours en M1
SPIKE_PERCENTILE = 99.5

WINDOWS = [3, 5, 10, 15, 30, 60]

TELEGRAM_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")


# ==========================================================
# OUTILS
# ==========================================================

def log(message):
    print(f"[BOOM1000] {message}")


def safe_div(a, b):
    return a / b.replace(0, np.nan)


def detect_column(df, possibilities):
    columns = {str(c).lower().strip(): c for c in df.columns}

    for name in possibilities:
        if name in columns:
            return columns[name]

    return None


def load_data():

    if not os.path.exists(CSV_FILE):
        raise FileNotFoundError(
            f"CSV introuvable : {CSV_FILE}"
        )

    df = pd.read_csv(CSV_FILE)

    time_col = detect_column(
        df, ["time", "timestamp", "date", "datetime"]
    )

    open_col = detect_column(df, ["open", "o"])
    high_col = detect_column(df, ["high", "h"])
    low_col = detect_column(df, ["low", "l"])
    close_col = detect_column(df, ["close", "c"])
    volume_col = detect_column(
        df, ["volume", "vol", "tick_volume"]
    )

    required = [
        time_col,
        open_col,
        high_col,
        low_col,
        close_col
    ]

    if any(x is None for x in required):
        raise ValueError(
            "Colonnes nécessaires : time, open, high, low, close"
        )

    data = pd.DataFrame()

    raw_time = df[time_col]

    if pd.api.types.is_numeric_dtype(raw_time):
        numeric_time = pd.to_numeric(raw_time, errors="coerce")
        median_time = numeric_time.dropna().median()

        unit = "ms" if median_time > 1e11 else "s"

        data["time"] = pd.to_datetime(
            numeric_time,
            unit=unit,
            errors="coerce",
            utc=True
        )
    else:
        data["time"] = pd.to_datetime(
            raw_time,
            errors="coerce",
            utc=True
        )

    for name, col in [
        ("open", open_col),
        ("high", high_col),
        ("low", low_col),
        ("close", close_col)
    ]:
        data[name] = pd.to_numeric(
            df[col], errors="coerce"
        )

    if volume_col is not None:
        data["volume"] = pd.to_numeric(
            df[volume_col], errors="coerce"
        )
    else:
        data["volume"] = np.nan

    data = data.dropna(
        subset=["time", "open", "high", "low", "close"]
    )

    data = data.sort_values("time")
    data = data.drop_duplicates("time")
    data = data.reset_index(drop=True)

    if len(data) < 100:
        raise ValueError(
            "Pas assez de données pour une analyse fiable."
        )

    return data


# ==========================================================
# ANALYSE DÉTAILLÉE DES BOUGIES
# ==========================================================

def calculate_features(df):

    d = df.copy()

    # Corps et amplitude
    d["range"] = d["high"] - d["low"]

    d["body"] = abs(d["close"] - d["open"])

    d["body_ratio"] = safe_div(
        d["body"], d["range"]
    )

    # Mèches
    d["upper_wick"] = (
        d["high"] - d[["open", "close"]].max(axis=1)
    )

    d["lower_wick"] = (
        d[["open", "close"]].min(axis=1) - d["low"]
    )

    d["upper_wick_ratio"] = safe_div(
        d["upper_wick"], d["range"]
    )

    d["lower_wick_ratio"] = safe_div(
        d["lower_wick"], d["range"]
    )

    d["wick_total"] = (
        d["upper_wick"] + d["lower_wick"]
    )

    d["wick_body_ratio"] = safe_div(
        d["wick_total"], d["body"]
    )

    # Direction
    d["direction"] = np.select(
        [
            d["close"] > d["open"],
            d["close"] < d["open"]
        ],
        [1, -1],
        default=0
    )

    d["green"] = (d["direction"] == 1).astype(int)
    d["red"] = (d["direction"] == -1).astype(int)
    d["doji"] = (d["direction"] == 0).astype(int)

    # Variation de prix
    d["change"] = d["close"].diff()

    d["absolute_change"] = d["change"].abs()

    d["return_pct"] = (
        d["close"].pct_change() * 100
    )

    # Amplitude relative
    d["range_pct"] = (
        safe_div(d["range"], d["close"]) * 100
    )

    # True Range
    previous_close = d["close"].shift(1)

    d["true_range"] = pd.concat(
        [
            d["high"] - d["low"],
            (d["high"] - previous_close).abs(),
            (d["low"] - previous_close).abs()
        ],
        axis=1
    ).max(axis=1)

    # Accélération du mouvement
    d["speed"] = d["absolute_change"]

    d["acceleration"] = d["speed"].diff()

    d["acceleration_abs"] = (
        d["acceleration"].abs()
    )

    # Position de clôture dans la bougie
    d["close_position"] = safe_div(
        d["close"] - d["low"],
        d["range"]
    )

    # ======================================================
    # STATISTIQUES GLISSANTES
    # ======================================================

    for w in WINDOWS:

        d[f"range_mean_{w}"] = (
            d["range"].rolling(w).mean()
        )

        d[f"body_mean_{w}"] = (
            d["body"].rolling(w).mean()
        )

        d[f"speed_mean_{w}"] = (
            d["speed"].rolling(w).mean()
        )

        d[f"volatility_{w}"] = (
            d["return_pct"].rolling(w).std()
        )

        d[f"green_count_{w}"] = (
            d["green"].rolling(w).sum()
        )

        d[f"red_count_{w}"] = (
            d["red"].rolling(w).sum()
        )

        d[f"range_std_{w}"] = (
            d["range"].rolling(w).std()
        )

    # ======================================================
    # COMPRESSION ET EXPANSION
    # ======================================================

    d["range_ratio_5_30"] = safe_div(
        d["range_mean_5"],
        d["range_mean_30"]
    )

    d["speed_ratio_5_30"] = safe_div(
        d["speed_mean_5"],
        d["speed_mean_30"]
    )

    d["volatility_ratio_5_30"] = safe_div(
        d["volatility_5"],
        d["volatility_30"]
    )

    d["compression"] = (
        d["range_ratio_5_30"] < 0.70
    ).astype(int)

    d["expansion"] = (
        d["range_ratio_5_30"] > 1.50
    ).astype(int)

    # ======================================================
    # Z-SCORE
    # ======================================================

    for col in ["range", "speed", "body"]:

        mean = d[col].rolling(60).mean()
        std = d[col].rolling(60).std()

        d[f"{col}_zscore"] = safe_div(
            d[col] - mean,
            std
        )

    return d


# ==========================================================
# DÉTECTION DES SPIKES VERTS
# ==========================================================

def detect_spikes(df):

    d = df.copy()

    # Seuil calculé uniquement avec les bougies précédentes
    previous_threshold = (
        d["range"]
        .rolling(
            SPIKE_LOOKBACK,
            min_periods=100
        )
        .quantile(SPIKE_PERCENTILE / 100)
        .shift(1)
    )

    d["spike_threshold"] = previous_threshold

    d["spike"] = (
        (d["direction"] == 1) &
        (d["range"] >= d["spike_threshold"])
    )

    d["spike"] = d["spike"].fillna(False)

    return d


# ==========================================================
# COMPTAGE DES SÉQUENCES ROUGES ET VERTES
# ==========================================================

def candle_sequences(df):

    d = df.copy()

    red_streak = []
    green_streak = []

    r = 0
    g = 0

    for direction in d["direction"]:

        if direction == -1:
            r += 1
            g = 0

        elif direction == 1:
            g += 1
            r = 0

        else:
            r = 0
            g = 0

        red_streak.append(r)
        green_streak.append(g)

    d["red_streak"] = red_streak
    d["green_streak"] = green_streak

    return d


# ==========================================================
# ANALYSE AVANT ET APRÈS CHAQUE SPIKE
# ==========================================================

def analyze_spikes(df):

    before_rows = []
    after_rows = []
    profile_rows = []

    spike_positions = np.where(
        df["spike"].values
    )[0]

    for number, pos in enumerate(spike_positions):

        if pos < PRE_MINUTES:
            continue

        if pos + AFTER_MINUTES >= len(df):
            continue

        spike = df.iloc[pos]

        before = df.iloc[
            pos - PRE_MINUTES:pos
        ].copy()

        after = df.iloc[
            pos + 1:pos + AFTER_MINUTES + 1
        ].copy()

        # Enregistrer chaque bougie avant le spike
        for offset, (_, row) in enumerate(
            before.iterrows(),
            start=-PRE_MINUTES
        ):

            item = row.to_dict()

            item["spike_number"] = number
            item["minutes_before_spike"] = offset

            before_rows.append(item)

        # Bougies après le spike
        for offset, (_, row) in enumerate(
            after.iterrows(),
            start=1
        ):

            item = row.to_dict()

            item["spike_number"] = number
            item["minutes_after_spike"] = offset

            after_rows.append(item)

        # Profil par minute avant le spike
        for offset, (_, row) in enumerate(
            before.iterrows(),
            start=-PRE_MINUTES
        ):

            profile_rows.append({
                "spike_number": number,
                "minutes_before_spike": offset,
                "range": row["range"],
                "body": row["body"],
                "speed": row["speed"],
                "acceleration": row["acceleration"],
                "volatility_5": row["volatility_5"],
                "volatility_15": row["volatility_15"],
                "range_ratio_5_30": row["range_ratio_5_30"],
                "speed_ratio_5_30": row["speed_ratio_5_30"],
                "upper_wick": row["upper_wick"],
                "lower_wick": row["lower_wick"],
                "direction": row["direction"]
            })

    return (
        pd.DataFrame(before_rows),
        pd.DataFrame(after_rows),
        pd.DataFrame(profile_rows)
    )


# ==========================================================
# STATISTIQUES PAR NOMBRE DE BOUGIES ROUGES
# ==========================================================

def red_statistics(df):

    results = []

    streaks = df["red_streak"].value_counts()

    for count in range(1, 31):

        frequency = int(streaks.get(count, 0))

        results.append({
            "red_candles": count,
            "frequency": frequency
        })

    return pd.DataFrame(results)


# ==========================================================
# COMPARAISON NORMAL / AVANT SPIKE
# ==========================================================

def compare_normal_vs_pre(df, before_df):

    features = [
        "range",
        "body",
        "speed",
        "acceleration",
        "volatility_5",
        "volatility_15",
        "range_ratio_5_30",
        "speed_ratio_5_30",
        "upper_wick",
        "lower_wick"
    ]

    normal = df[df["spike"] == False]

    results = []

    for feature in features:

        if feature not in df.columns:
            continue

        normal_mean = normal[feature].mean()

        pre_mean = before_df[feature].mean()

        if pd.isna(normal_mean) or pd.isna(pre_mean):
            continue

        difference = (
            (pre_mean - normal_mean) /
            normal_mean * 100
            if normal_mean != 0 else np.nan
        )

        results.append({
            "feature": feature,
            "normal_mean": normal_mean,
            "pre_spike_mean": pre_mean,
            "difference_percent": difference
        })

    return pd.DataFrame(results)


# ==========================================================
# RAPPORT
# ==========================================================

def generate_report(
    df,
    spikes,
    before_df,
    after_df,
    comparison
):

    total = len(df)
    total_spikes = len(spikes)

    latest = df.iloc[-1]

    lines = []

    lines.append("BOOM1000 M1 - ANALYSE")
    lines.append("=" * 35)

    lines.append(f"Total bougies : {total}")
    lines.append(f"Total spikes verts : {total_spikes}")

    lines.append(
        f"Dernière bougie : {latest['time']}"
    )

    lines.append(
        f"Dernière amplitude : {latest['range']:.5f}"
    )

    lines.append(
        f"Volatilité M5 : {latest['volatility_5']:.5f}"
    )

    lines.append(
        f"Volatilité M15 : {latest['volatility_15']:.5f}"
    )

    lines.append(
        f"Compression : {latest['compression']}"
    )

    lines.append(
        f"Expansion : {latest['expansion']}"
    )

    lines.append("")

    lines.append("COMPARAISON NORMAL / AVANT SPIKE")
    lines.append("-" * 35)

    if not comparison.empty:

        for _, row in comparison.iterrows():

            lines.append(
                f"{row['feature']} : "
                f"{row['difference_percent']:.2f}%"
            )

    else:
        lines.append("Données insuffisantes.")

    lines.append("")
    lines.append("DERNIÈRE ACTIVITÉ")

    lines.append(
        f"Vitesse : {latest['speed']:.5f}"
    )

    lines.append(
        f"Accélération : {latest['acceleration']:.5f}"
    )

    lines.append(
        f"Mèche haute : {latest['upper_wick']:.5f}"
    )

    lines.append(
        f"Mèche basse : {latest['lower_wick']:.5f}"
    )

    lines.append(
        f"Corps : {latest['body']:.5f}"
    )

    report = "\n".join(lines)

    with open(
        OUTPUT_DIR / "LATEST_REPORT.txt",
        "w",
        encoding="utf-8"
    ) as f:

        f.write(report)

    return report


# ==========================================================
# TELEGRAM
# ==========================================================

def send_telegram(message):

    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:

        log("Telegram non configuré.")
        return

    url = (
        f"https://api.telegram.org/"
        f"bot{TELEGRAM_TOKEN}/sendMessage"
    )

    payload = urllib.parse.urlencode({
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message
    }).encode()

    request = urllib.request.Request(
        url,
        data=payload,
        method="POST"
    )

    try:

        with urllib.request.urlopen(
            request,
            timeout=20
        ) as response:

            log("Telegram envoyé.")

    except Exception as error:

        log(f"Erreur Telegram : {error}")


# ==========================================================
# MAIN
# ==========================================================

def main():

    OUTPUT_DIR.mkdir(
        parents=True,
        exist_ok=True
    )

    log("Chargement CSV...")

    df = load_data()

    log(f"{len(df)} bougies chargées.")

    log("Calcul des caractéristiques...")

    df = calculate_features(df)

    df = candle_sequences(df)

    log("Détection des spikes...")

    df = detect_spikes(df)

    spikes = df[df["spike"]].copy()

    log(f"{len(spikes)} spikes détectés.")

    log("Analyse avant/après spikes...")

    before_df, after_df, profile_df = analyze_spikes(df)

    log("Calcul des statistiques...")

    red_stats = red_statistics(df)

    comparison = compare_normal_vs_pre(
        df,
        before_df
    )

    # ======================================================
    # EXPORT CSV
    # ======================================================

    df.to_csv(
        OUTPUT_DIR / "CANDLE_FEATURES.csv",
        index=False
    )

    spikes.to_csv(
        OUTPUT_DIR / "SPIKES.csv",
        index=False
    )

    before_df.to_csv(
        OUTPUT_DIR / "BEFORE_SPIKES.csv",
        index=False
    )

    after_df.to_csv(
        OUTPUT_DIR / "AFTER_SPIKES.csv",
        index=False
    )

    profile_df.to_csv(
        OUTPUT_DIR / "PRE_SPIKE_PROFILE.csv",
        index=False
    )

    red_stats.to_csv(
        OUTPUT_DIR / "RED_CANDLE_STATISTICS.csv",
        index=False
    )

    comparison.to_csv(
        OUTPUT_DIR / "NORMAL_VS_PRE_SPIKE.csv",
        index=False
    )

    # ======================================================
    # PROFIL MOYEN PAR MINUTE AVANT SPIKE
    # ======================================================

    if not profile_df.empty:

        pre_profile = (
            profile_df
            .groupby("minutes_before_spike")
            .mean(numeric_only=True)
            .reset_index()
        )

        pre_profile.to_csv(
            OUTPUT_DIR / "PRE_SPIKE_WINDOWS.csv",
            index=False
        )

    # ======================================================
    # RAPPORT
    # ======================================================

    report = generate_report(
        df,
        spikes,
        before_df,
        after_df,
        comparison
    )

    # Résumé JSON
    summary = {
        "total_candles": int(len(df)),
        "total_spikes": int(len(spikes)),
        "total_before_candles": int(len(before_df)),
        "total_after_candles": int(len(after_df)),
        "last_candle": str(df.iloc[-1]["time"])
    }

    with open(
        OUTPUT_DIR / "SUMMARY.json",
        "w",
        encoding="utf-8"
    ) as f:

        json.dump(
            summary,
            f,
            indent=4
        )

    # Telegram
    send_telegram(report)

    log("Analyse terminée.")


if __name__ == "__main__":

    main()