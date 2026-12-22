import os
import json
import time
import math
import logging
from datetime import datetime, timezone

import pandas as pd
import websocket

# ==========================================
# CONFIGURATION
# ==========================================

SYMBOL = "BOOM1000"
APP_ID = "1089"

START_DATE = os.getenv("START_DATE", "2025-01-01")
END_DATE = os.getenv("END_DATE", "")

OUTPUT_DIR = "data"

CHUNK_DAYS = 3
PAUSE = 2.1

SPIKE_QUANTILE = 0.995
ROLLING_MINUTES = 10080
PRE_SPIKE_MINUTES = 30

os.makedirs(OUTPUT_DIR, exist_ok=True)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(message)s"
)


# ==========================================
# DATE
# ==========================================

def to_epoch(date_text):

    dt = datetime.fromisoformat(
        date_text.replace("Z", "+00:00")
    )

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)

    return int(dt.timestamp())


# ==========================================
# CONNECTION DERIV
# ==========================================

def connect():

    url = (
        f"wss://ws.derivws.com/websockets/v3"
        f"?app_id={APP_ID}"
    )

    return websocket.create_connection(
        url,
        timeout=45
    )


# ==========================================
# DOWNLOAD M1
# ==========================================

def get_candles(ws, start, end):

    request = {
        "ticks_history": SYMBOL,
        "start": int(start),
        "end": int(end),
        "style": "candles",
        "granularity": 60,
        "count": 4320,
        "adjust_start_time": 1
    }

    ws.send(json.dumps(request))

    deadline = time.time() + 60

    while time.time() < deadline:

        response = json.loads(ws.recv())

        if "error" in response:

            raise RuntimeError(
                response["error"].get("message")
            )

        if "candles" in response:

            return response["candles"]

    raise TimeoutError("Deriv timeout")


def download_m1():

    start = to_epoch(START_DATE)

    if END_DATE:

        end = to_epoch(END_DATE)

    else:

        end = int(
            datetime.now(timezone.utc).timestamp()
        )

    if end <= start:

        raise ValueError("Invalid date range")

    ws = connect()

    rows = []

    cursor = start

    try:

        while cursor < end:

            chunk_end = min(
                cursor + CHUNK_DAYS * 86400,
                end
            )

            logging.info(
                "Downloading %s",
                datetime.fromtimestamp(
                    cursor,
                    timezone.utc
                )
            )

            candles = get_candles(
                ws,
                cursor,
                chunk_end
            )

            for c in candles:

                epoch = int(c["epoch"])

                rows.append({

                    "epoch": epoch,

                    "datetime_utc":
                        datetime.fromtimestamp(
                            epoch,
                            timezone.utc
                        ).strftime(
                            "%Y-%m-%d %H:%M:%S"
                        ),

                    "open": float(c["open"]),
                    "high": float(c["high"]),
                    "low": float(c["low"]),
                    "close": float(c["close"])

                })

            cursor = chunk_end

            time.sleep(PAUSE)

    finally:

        ws.close()

    if not rows:

        raise RuntimeError(
            "No historical candles received"
        )

    df = pd.DataFrame(rows)

    df = df.drop_duplicates(
        subset=["epoch"]
    )

    df = df.sort_values(
        "epoch"
    ).reset_index(drop=True)

    df.to_csv(
        f"{OUTPUT_DIR}/BOOM1000_M1.csv",
        index=False
    )

    logging.info(
        "M1 downloaded: %s candles",
        len(df)
    )

    return df


# ==========================================
# CANDLE ANALYSIS
# ==========================================

def calculate_features(df):

    x = df.copy()

    previous_close = x["close"].shift(1)

    x["range"] = (
        x["high"] - x["low"]
    )

    x["body"] = (
        x["close"] - x["open"]
    )

    x["body_abs"] = x["body"].abs()

    x["upper_wick"] = (
        x["high"]
        - x[["open", "close"]].max(axis=1)
    )

    x["lower_wick"] = (
        x[["open", "close"]].min(axis=1)
        - x["low"]
    )

    x["direction"] = x["body"].apply(
        lambda v:
        "GREEN" if v > 0
        else "RED" if v < 0
        else "FLAT"
    )

    x["return"] = x["close"].pct_change()

    x["true_range"] = pd.concat(
        [
            x["high"] - x["low"],
            (x["high"] - previous_close).abs(),
            (x["low"] - previous_close).abs()
        ],
        axis=1
    ).max(axis=1)

    # VOLATILITY

    for period in [5, 15, 30]:

        x[f"volatility_{period}"] = (
            x["return"]
            .rolling(period, min_periods=period)
            .std()
        )

        x[f"range_mean_{period}"] = (
            x["range"]
            .rolling(period, min_periods=period)
            .mean()
        )

    # SPEED PROXY

    x["speed_1m"] = (
        x["close"] - previous_close
    ).abs()

    for period in [5, 15, 30]:

        x[f"speed_mean_{period}"] = (
            x["speed_1m"]
            .rolling(period, min_periods=period)
            .mean()
        )

    # CANDLE COUNTS

    for period in [5, 10, 15, 30]:

        x[f"green_count_{period}"] = (
            (x["body"] > 0)
            .rolling(period)
            .sum()
        )

        x[f"red_count_{period}"] = (
            (x["body"] < 0)
            .rolling(period)
            .sum()
        )

    # WICK RATIOS

    x["upper_wick_ratio"] = (
        x["upper_wick"]
        / x["range"].replace(0, float("nan"))
    )

    x["lower_wick_ratio"] = (
        x["lower_wick"]
        / x["range"].replace(0, float("nan"))
    )

    # SPIKE THRESHOLD

    x["spike_threshold"] = (
        x["range"]
        .shift(1)
        .rolling(
            ROLLING_MINUTES,
            min_periods=300
        )
        .quantile(SPIKE_QUANTILE)
    )

    x["is_green_spike"] = (
        (x["body"] > 0)
        & x["spike_threshold"].notna()
        & (
            x["range"]
            >= x["spike_threshold"]
        )
    )

    # RELATIVE CHANGES

    x["range_vs_30m"] = (
        x["range"]
        / x["range_mean_30"].replace(0, float("nan"))
    )

    x["speed_vs_15m"] = (
        x["speed_1m"]
        / x["speed_mean_15"].replace(0, float("nan"))
    )

    return x


# ==========================================
# PRE-SPIKE ANALYSIS
# ==========================================

def analyze_spikes(features):

    spike_positions = features.index[
        features["is_green_spike"]
    ].tolist()

    before_rows = []
    spike_rows = []

    metrics = [

        "range",
        "body_abs",

        "upper_wick",
        "lower_wick",

        "volatility_5",
        "volatility_15",
        "volatility_30",

        "speed_1m",
        "speed_mean_5",
        "speed_mean_15",

        "range_mean_5",
        "range_mean_15",
        "range_mean_30",

        "range_vs_30m",
        "speed_vs_15m",

        "green_count_5",
        "red_count_5",

        "green_count_15",
        "red_count_15"

    ]

    for event_id, position in enumerate(
        spike_positions,
        start=1
    ):

        spike = features.iloc[position]

        spike_rows.append({

            "event_id": event_id,

            "datetime_utc":
                spike["datetime_utc"],

            "open": spike["open"],
            "high": spike["high"],
            "low": spike["low"],
            "close": spike["close"],

            "spike_range": spike["range"],

            "spike_body": spike["body"],

            "threshold":
                spike["spike_threshold"]

        })

        first = max(
            0,
            position - PRE_SPIKE_MINUTES
        )

        for j in range(first, position):

            row = features.iloc[j]

            record = {

                "event_id": event_id,

                "spike_datetime":
                    spike["datetime_utc"],

                "candle_datetime":
                    row["datetime_utc"],

                "minutes_before_spike":
                    position - j

            }

            for metric in metrics:

                record[metric] = row[metric]

            before_rows.append(record)

    # SPIKES

    pd.DataFrame(
        spike_rows
    ).to_csv(
        f"{OUTPUT_DIR}/SPIKES.csv",
        index=False
    )

    # BEFORE SPIKES

    before = pd.DataFrame(
        before_rows
    )

    before.to_csv(
        f"{OUTPUT_DIR}/BEFORE_SPIKES.csv",
        index=False
    )

    # PROFILE

    if not before.empty:

        profile = before.groupby(
            "minutes_before_spike"
        )[metrics].mean()

        profile.to_csv(
            f"{OUTPUT_DIR}/PRE_SPIKE_PROFILE.csv"
        )

    # NORMAL VS PRE-SPIKE

    marked = features.copy()

    marked["before_spike"] = False

    for position in spike_positions:

        first = max(
            0,
            position - PRE_SPIKE_MINUTES
        )

        if position > first:

            marked.loc[
                marked.index[first:position],
                "before_spike"
            ] = True

    compare_metrics = [

        "range",
        "body_abs",

        "upper_wick",
        "lower_wick",

        "volatility_5",
        "volatility_15",

        "speed_1m",
        "speed_mean_15",

        "range_mean_15"

    ]

    comparison = marked.groupby(
        "before_spike"
    )[compare_metrics].mean()

    comparison.to_csv(
        f"{OUTPUT_DIR}/NORMAL_VS_PRE_SPIKE.csv"
    )

    logging.info(
        "Green spikes detected: %s",
        len(spike_positions)
    )

    return len(spike_positions)


# ==========================================
# MAIN
# ==========================================

def main():

    logging.info("BOOM1000 M1 ANALYSIS STARTED")

    df = download_m1()

    features = calculate_features(df)

    features.to_csv(
        f"{OUTPUT_DIR}/CANDLE_FEATURES.csv",
        index=False
    )

    spike_count = analyze_spikes(
        features
    )

    with open(
        f"{OUTPUT_DIR}/REPORT.txt",
        "w",
        encoding="utf-8"
    ) as report:

        report.write(
            "BOOM1000 M1 PRE-SPIKE REPORT\n"
        )

        report.write(
            f"Candles: {len(features)}\n"
        )

        report.write(
            f"Green spikes: {spike_count}\n"
        )

        report.write(
            f"Start: {START_DATE}\n"
        )

        report.write(
            f"End: {END_DATE or 'NOW UTC'}\n"
        )

        report.write(
            "Spike threshold: rolling 99.5% quantile\n"
        )

        report.write(
            "Pre-spike observation: 30 minutes\n"
        )

        report.write(
            "Speed is an OHLC proxy; real tick speed and "
            "slippage require additional data.\n"
        )

    logging.info(
        "ANALYSIS COMPLETED"
    )


if __name__ == "__main__":

    main()