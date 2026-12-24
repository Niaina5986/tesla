import os
import csv
import json
import time
import math
import statistics
import urllib.request
from collections import defaultdict

import websocket

# ==========================================
# CONFIGURATION
# ==========================================

DERIV_WS = "wss://api.derivws.com/trading/v1/options/ws/public"

TICK_LIMIT = 5000

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

DATA_DIR = "data"

TICK_FILE = f"{DATA_DIR}/boom1000_ticks.csv"
STATE_FILE = "telegram_state.json"

os.makedirs(DATA_DIR, exist_ok=True)


# ==========================================
# TELEGRAM API
# ==========================================

def telegram(method, data):

    if not BOT_TOKEN:
        raise Exception("TELEGRAM_BOT_TOKEN manquant")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"

    body = json.dumps(data).encode()

    request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(request, timeout=30) as response:

        result = json.loads(response.read())

    if not result.get("ok"):
        raise Exception(f"Telegram error: {result}")

    return result


def send_message(message):

    telegram("sendMessage", {
        "chat_id": CHAT_ID,
        "text": message
    })


def create_button():

    telegram("sendMessage", {

        "chat_id": CHAT_ID,

        "text": "🔬 BOOM1000 M1",

        "reply_markup": {

            "inline_keyboard": [[
                {
                    "text": "🔬 ANALYSE",
                    "callback_data": "analyse"
                }
            ]]
        }
    })


# ==========================================
# TELEGRAM STATE
# ==========================================

def load_state():

    if os.path.exists(STATE_FILE):

        with open(STATE_FILE) as f:
            return json.load(f)

    return {"offset": 0}


def save_state(state):

    with open(STATE_FILE, "w") as f:
        json.dump(state, f)


# ==========================================
# DERIV CONNECTION
# ==========================================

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

            if response.get("msg_type") == "active_symbols":
                return response["active_symbols"]

            if response.get("msg_type") == "history":
                return response["history"]

        raise TimeoutError("Deriv timeout")

    finally:

        ws.close()


# ==========================================
# FIND BOOM1000 SYMBOL
# ==========================================

def get_symbol():

    print("Recherche BOOM1000...")

    symbols = deriv_request({

        "active_symbols": "brief",

        "req_id": 1

    })

    for item in symbols:

        symbol = item.get("symbol", "")

        name = item.get("display_name", "")

        if (
            "BOOM1000" in symbol.upper()
            or "BOOM 1000" in name.upper()
        ):

            print("BOOM1000 trouvé :", symbol)

            return symbol

    raise Exception("BOOM1000 introuvable")


# ==========================================
# DOWNLOAD TICKS
# ==========================================

def get_ticks():

    symbol = get_symbol()

    print("Téléchargement des ticks...")

    history = deriv_request({

        "ticks_history": symbol,

        "count": TICK_LIMIT,

        "end": "latest",

        "style": "ticks",

        "req_id": 2

    })

    ticks = [

        (int(timestamp), float(price))

        for timestamp, price in zip(
            history["times"],
            history["prices"]
        )

    ]

    print("Ticks reçus :", len(ticks))

    return ticks


# ==========================================
# SAVE HISTORICAL DATA
# ==========================================

def save_ticks(new_ticks):

    old = {}

    if os.path.exists(TICK_FILE):

        with open(TICK_FILE) as f:

            reader = csv.DictReader(f)

            for row in reader:

                old[int(row["time"])] = float(row["price"])

    for timestamp, price in new_ticks:

        old[timestamp] = price

    ordered = sorted(old.items())[-100000:]

    with open(TICK_FILE, "w", newline="") as f:

        writer = csv.writer(f)

        writer.writerow(["time", "price"])

        writer.writerows(ordered)

    print("Historique sauvegardé :", len(ordered))


# ==========================================
# LOAD TICKS
# ==========================================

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


# ==========================================
# BUILD M1 CANDLES
# ==========================================

def build_candles(ticks):

    grouped = defaultdict(list)

    for timestamp, price in ticks:

        minute = timestamp // 60

        grouped[minute].append(price)

    candles = []

    current_minute = int(time.time()) // 60

    for minute in sorted(grouped):

        if minute >= current_minute:
            continue

        prices = grouped[minute]

        candles.append({

            "time": minute,

            "open": prices[0],

            "high": max(prices),

            "low": min(prices),

            "close": prices[-1],

            "ticks": prices

        })

    return candles


# ==========================================
# RSI
# ==========================================

def calculate_rsi(values, period):

    if len(values) < period + 1:
        return 50.0

    changes = [

        values[i] - values[i - 1]

        for i in range(1, len(values))

    ]

    recent = changes[-period:]

    gains = [max(x, 0) for x in recent]

    losses = [abs(min(x, 0)) for x in recent]

    avg_gain = sum(gains) / period

    avg_loss = sum(losses) / period

    if avg_loss == 0:
        return 100.0

    rs = avg_gain / avg_loss

    return 100 - (100 / (1 + rs))


# ==========================================
# MICROSCOPIC FEATURES
# ==========================================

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

        ticks[i] - ticks[i - 1]

        for i in range(1, len(ticks))

    ]

    total = max(len(changes), 1)

    up = sum(x > 0 for x in changes)

    down = sum(x < 0 for x in changes)

    reversals = sum(

        changes[i] * changes[i - 1] < 0

        for i in range(1, len(changes))

    )

    path = sum(abs(x) for x in changes)

    net = abs(ticks[-1] - ticks[0])

    volatility = (

        statistics.pstdev(changes)

        if len(changes) > 1 else 0

    )

    avg_move = sum(abs(x) for x in changes) / total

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

        calculate_rsi(previous_closes, 4),

        calculate_rsi(previous_closes, 5),

        (c - o) / amplitude

    ]


# ==========================================
# NORMALIZATION
# ==========================================

def normalize(dataset, target):

    columns = list(zip(*dataset))

    means = [

        statistics.mean(column)

        for column in columns

    ]

    deviations = [

        statistics.pstdev(column) or 1

        for column in columns

    ]

    def transform(row):

        return [

            (x - mean) / deviation

            for x, mean, deviation in zip(
                row,
                means,
                deviations
            )

        ]

    return (

        [transform(row) for row in dataset],

        transform(target)

    )


# ==========================================
# KNN PREDICTION
# ==========================================

def predict_next(candles):

    if len(candles) < 80:

        raise Exception("Historique insuffisant")

    features = []

    labels = []

    closes = [

        candle["close"]

        for candle in candles

    ]

    for i in range(10, len(candles) - 1):

        vector = extract_features(

            candles[i],

            closes[:i + 1]

        )

        next_close = candles[i + 1]["close"]

        current_close = candles[i]["close"]

        if next_close == current_close:
            continue

        label = int(next_close > current_close)

        features.append(vector)

        labels.append(label)

    if len(features) < 30:

        raise Exception("Données historiques insuffisantes")

    last = candles[-1]

    target = extract_features(

        last,

        closes

    )

    normalized, target = normalize(

        features,

        target

    )

    distances = []

    for row, label in zip(normalized, labels):

        distance = math.sqrt(

            sum(

                (a - b) ** 2

                for a, b in zip(row, target)

            )

        )

        distances.append((distance, label))

    nearest = sorted(distances)[:25]

    votes_up = sum(

        label

        for _, label in nearest

    )

    votes_down = len(nearest) - votes_up

    print("Votes UP :", votes_up)

    print("Votes DOWN :", votes_down)

    if votes_up == votes_down:

        raise Exception("Signal incertain")

    if votes_up > votes_down:

        return "⬆️"

    return "⬇️"


# ==========================================
# MAIN ANALYSIS
# ==========================================

def analyze():

    print("ANALYSE BOOM1000 M1")

    ticks = load_ticks()

    candles = build_candles(ticks)

    print("Bougies disponibles :", len(candles))

    if len(candles) < 80:

        raise Exception("Pas assez de bougies M1")

    direction = predict_next(candles)

    print("PREDICTION :", direction)

    send_message(direction)


# ==========================================
# TELEGRAM UPDATES
# ==========================================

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

            except Exception as error:

                print("ANALYSIS ERROR:", error)

                send_message("⚠️")

    save_state(state)


# ==========================================
# MAIN WORKER
# ==========================================

def main():

    print("==============================")

    print("BOOM1000 MICROSCOPIC BOT")

    print("==============================")

    if not BOT_TOKEN or not CHAT_ID:

        raise Exception("Configuration Telegram manquante")

    ticks = get_ticks()

    if not ticks:

        raise Exception("Aucun tick reçu")

    save_ticks(ticks)

    if not os.path.exists(STATE_FILE):

        create_button()

    process_updates()

    print("WORKER FINISHED")


if __name__ == "__main__":

    main()