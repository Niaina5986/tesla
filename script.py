import os
import csv
import json
import time
import math
import statistics
import urllib.request
import urllib.parse
from collections import defaultdict

import websocket

# =====================================
# CONFIGURATION
# =====================================

DERIV_WS = "wss://api.derivws.com/trading/v1/options/ws/public"

SYMBOL = "BOOM1000"
TICK_LIMIT = 5000

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

DATA_DIR = "data"
TICK_FILE = f"{DATA_DIR}/boom1000_ticks.csv"
STATE_FILE = "telegram_state.json"

os.makedirs(DATA_DIR, exist_ok=True)


# =====================================
# TELEGRAM
# =====================================

def telegram(method, data):

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"

    body = json.dumps(data).encode()

    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read())


def send_message(text):

    telegram("sendMessage", {
        "chat_id": CHAT_ID,
        "text": text
    })


def create_button():

    telegram("sendMessage", {
        "chat_id": CHAT_ID,
        "text": "🔬 BOOM1000 M1 — MICROSCOPE",
        "reply_markup": {
            "inline_keyboard": [
                [{
                    "text": "🔬 ANALYSE",
                    "callback_data": "analyse"
                }]
            ]
        }
    })


def load_state():

    if os.path.exists(STATE_FILE):

        with open(STATE_FILE) as f:
            return json.load(f)

    return {"offset": 0}


def save_state(state):

    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


# =====================================
# DERIV API
# =====================================

def deriv_request(payload):

    ws = websocket.create_connection(
        DERIV_WS,
        timeout=30
    )

    try:

        ws.send(json.dumps(payload))

        deadline = time.time() + 30

        while time.time() < deadline:

            response = json.loads(ws.recv())

            if response.get("error"):
                raise Exception(response["error"])

            if response.get("msg_type") == "history":
                return response["history"]

            if response.get("msg_type") == "active_symbols":
                return response["active_symbols"]

        raise TimeoutError("Deriv API timeout")

    finally:
        ws.close()


def get_symbol():

    symbols = deriv_request({
        "active_symbols": "brief",
        "product_type": "basic",
        "req_id": 1
    })

    for item in symbols:

        symbol = item.get("symbol", "")

        name = item.get("display_name", "")

        if (
            "BOOM1000" in symbol.upper()
            or "BOOM 1000" in name.upper()
        ):
            return symbol

    raise Exception("BOOM1000 introuvable")


def get_ticks():

    symbol = get_symbol()

    history = deriv_request({
        "ticks_history": symbol,
        "count": TICK_LIMIT,
        "end": "latest",
        "style": "ticks",
        "req_id": 2
    })

    return [
        (int(t), float(p))
        for t, p in zip(
            history["times"],
            history["prices"]
        )
    ]


# =====================================
# STOCKAGE HISTORIQUE
# =====================================

def save_ticks(new_ticks):

    old = {}

    if os.path.exists(TICK_FILE):

        with open(TICK_FILE) as f:

            reader = csv.DictReader(f)

            for row in reader:

                key = int(row["time"])

                old[key] = float(row["price"])

    for timestamp, price in new_ticks:

        old[timestamp] = price

    # Conservation des 100 000 derniers ticks

    ordered = sorted(old.items())[-100000:]

    with open(TICK_FILE, "w", newline="") as f:

        writer = csv.writer(f)

        writer.writerow(["time", "price"])

        writer.writerows(ordered)


def load_ticks():

    ticks = []

    with open(TICK_FILE) as f:

        reader = csv.DictReader(f)

        for row in reader:

            ticks.append((
                int(row["time"]),
                float(row["price"])
            ))

    return ticks


# =====================================
# CONSTRUCTION BOUGIES M1
# =====================================

def build_candles(ticks):

    grouped = defaultdict(list)

    for timestamp, price in ticks:

        minute = timestamp // 60

        grouped[minute].append(price)

    candles = []

    current_minute = int(time.time()) // 60

    for minute in sorted(grouped):

        # Ne jamais analyser une bougie incomplète

        if minute >= current_minute:
            continue

        prices = grouped[minute]

        if not prices:
            continue

        candles.append({

            "time": minute,

            "open": prices[0],

            "high": max(prices),

            "low": min(prices),

            "close": prices[-1],

            "ticks": prices

        })

    return candles


# =====================================
# RSI
# =====================================

def calculate_rsi(values, period):

    if len(values) < period + 1:
        return 50

    changes = [
        values[i] - values[i-1]
        for i in range(1, len(values))
    ]

    recent = changes[-period:]

    gains = [
        max(x, 0)
        for x in recent
    ]

    losses = [
        abs(min(x, 0))
        for x in recent
    ]

    avg_gain = sum(gains) / period

    avg_loss = sum(losses) / period

    if avg_loss == 0:
        return 100

    rs = avg_gain / avg_loss

    return 100 - (100 / (1 + rs))


# =====================================
# MICROSCOPIE COMPLETE
# =====================================

def extract_features(candle, previous_closes):

    o = candle["open"]

    h = candle["high"]

    l = candle["low"]

    c = candle["close"]

    ticks = candle["ticks"]

    amplitude = max(h - l, 1e-12)

    body = abs(c - o)

    upper = h - max(o, c)

    lower = min(o, c) - l

    changes = [
        ticks[i] - ticks[i-1]
        for i in range(1, len(ticks))
    ]

    up = sum(x > 0 for x in changes)

    down = sum(x < 0 for x in changes)

    total = max(len(changes), 1)

    reversals = sum(
        changes[i] * changes[i-1] < 0
        for i in range(1, len(changes))
    )

    path = sum(abs(x) for x in changes)

    net = abs(ticks[-1] - ticks[0])

    volatility = (
        statistics.pstdev(changes)
        if len(changes) > 1 else 0
    )

    avg_move = (
        sum(abs(x) for x in changes) / total
    )

    return [

        body / amplitude,

        upper / amplitude,

        lower / amplitude,

        (c - l) / amplitude,

        len(ticks),

        up / total,

        down / total,

        reversals / total,

        net / max(path, 1e-12),

        avg_move / amplitude,

        volatility / amplitude,

        calculate_rsi(previous_closes, 1),

        calculate_rsi(previous_closes, 2),

        calculate_rsi(previous_closes, 3),

        calculate_rsi(previous_closes, 5),

        (c - o) / amplitude

    ]


# =====================================
# NORMALISATION
# =====================================

def normalize(dataset, target):

    columns = list(zip(*dataset))

    means = [
        statistics.mean(col)
        for col in columns
    ]

    deviations = [
        statistics.pstdev(col) or 1
        for col in columns
    ]

    def transform(row):

        return [
            (x - m) / d
            for x, m, d in zip(
                row, means, deviations
            )
        ]

    return (
        [transform(x) for x in dataset],
        transform(target)
    )


# =====================================
# PREDICTION KNN
# =====================================

def predict_next(candles):

    if len(candles) < 80:

        raise Exception(
            "Historique insuffisant pour analyser"
        )

    features = []

    labels = []

    closes = []

    for i, candle in enumerate(candles):

        closes.append(candle["close"])

        if i < 10:
            continue

        vector = extract_features(
            candle,
            closes[:-1]
        )

        if i + 1 < len(candles):

            next_close = candles[i+1]["close"]

            label = int(
                next_close > candle["close"]
            )

            features.append(vector)

            labels.append(label)

    # Dernière bougie terminée

    last = candles[-1]

    target = extract_features(
        last,
        [x["close"] for x in candles[:-1]]
        + [last["close"]]
    )

    normalized, target = normalize(
        features,
        target
    )

    distances = []

    for row, label in zip(normalized, labels):

        distance = math.sqrt(
            sum(
                (a-b)**2
                for a, b in zip(row, target)
            )
        )

        distances.append((distance, label))

    nearest = sorted(distances)[:25]

    votes_up = sum(
        label for _, label in nearest
    )

    votes_down = len(nearest) - votes_up

    return "⬆️" if votes_up > votes_down else "⬇️"


# =====================================
# ANALYSE
# =====================================

def analyze():

    ticks = load_ticks()

    candles = build_candles(ticks)

    direction = predict_next(candles)

    send_message(direction)


# =====================================
# TELEGRAM CALLBACK
# =====================================

def process_updates():

    state = load_state()

    updates = telegram("getUpdates", {

        "offset": state["offset"],

        "timeout": 0,

        "allowed_updates": ["callback_query"]

    })

    for update in updates.get("result", []):

        state["offset"] = update["update_id"] + 1

        callback = update.get("callback_query")

        if not callback:
            continue

        chat = str(
            callback["message"]["chat"]["id"]
        )

        telegram("answerCallbackQuery", {

            "callback_query_id": callback["id"]

        })

        if chat != str(CHAT_ID):
            continue

        if callback["data"] == "analyse":

            try:
                analyze()

            except Exception as e:

                print("ANALYSIS ERROR:", e)

                send_message("⚠️ Données insuffisantes")

    save_state(state)


# =====================================
# MAIN
# =====================================

def main():

    print("BOOM1000 MICROSCOPE START")

    ticks = get_ticks()

    save_ticks(ticks)

    print("Ticks enregistrés:", len(ticks))

    if not os.path.exists(STATE_FILE):

        create_button()

    process_updates()

    print("BOT WORKER FINISHED")


if __name__ == "__main__":
    main()