import os
import csv
import json
import time
import math
import statistics
import urllib.request
from collections import defaultdict

import websocket

# ==================================================
# CONFIGURATION
# ==================================================

DERIV_WS = "wss://api.derivws.com/trading/v1/options/ws/public"

TICK_LIMIT = 5000
MAX_TICKS = 100000
K_NEIGHBORS = 25

BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

DATA_DIR = "data"
TICK_FILE = f"{DATA_DIR}/boom1000_ticks.csv"
STATE_FILE = "telegram_state.json"

os.makedirs(DATA_DIR, exist_ok=True)


# ==================================================
# TELEGRAM
# ==================================================

def telegram(method, data):

    if not BOT_TOKEN:
        raise Exception("Token Telegram manquant")

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/{method}"

    request = urllib.request.Request(
        url,
        data=json.dumps(data).encode(),
        headers={"Content-Type": "application/json"}
    )

    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.loads(response.read())

    if not result.get("ok"):
        raise Exception(f"Telegram : {result}")

    return result


def send_message(message):

    telegram("sendMessage", {
        "chat_id": CHAT_ID,
        "text": message
    })


def create_button():

    print("Création du bouton Telegram...")

    result = telegram("sendMessage", {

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

    message_id = result["result"]["message_id"]

    print("Bouton créé :", message_id)

    return message_id


# ==================================================
# TELEGRAM STATE
# ==================================================

def load_state():

    if os.path.exists(STATE_FILE):

        with open(STATE_FILE) as f:
            state = json.load(f)

    else:

        state = {}

    state.setdefault("offset", 0)
    state.setdefault("button_message_id", None)

    return state


def save_state(state):

    with open(STATE_FILE, "w") as f:

        json.dump(state, f, indent=2)


# ==================================================
# DERIV CONNECTION
# ==================================================

def deriv_request(payload, expected_type):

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

                raise Exception(
                    f"Deriv API : {response['error']}"
                )

            if response.get("msg_type") == expected_type:

                return response

        raise TimeoutError(
            f"Réponse Deriv absente : {expected_type}"
        )

    finally:

        ws.close()


# ==================================================
# FIND BOOM1000
# ==================================================

def get_symbol():

    print("Recherche BOOM1000...")

    response = deriv_request(
        {
            "active_symbols": "brief",
            "req_id": 1
        },
        "active_symbols"
    )

    symbols = response.get("active_symbols", [])

    print("Marchés reçus :", len(symbols))

    for item in symbols:

        symbol = str(
            item.get("underlying_symbol")
            or item.get("symbol")
            or ""
        )

        name = str(
            item.get("underlying_symbol_name")
            or item.get("display_name")
            or ""
        )

        normalized_symbol = symbol.upper().replace(" ", "")
        normalized_name = name.upper().replace(" ", "")

        if (
            "BOOM1000" in normalized_symbol
            or "BOOM1000" in normalized_name
        ):

            print("BOOM1000 trouvé :", symbol)

            return symbol

    raise Exception(
        "BOOM1000 introuvable. Vérifier les marchés Deriv."
    )


# ==================================================
# DOWNLOAD TICKS
# ==================================================

def get_ticks():

    symbol = get_symbol()

    print("Téléchargement des ticks...")

    response = deriv_request(
        {
            "ticks_history": symbol,
            "count": TICK_LIMIT,
            "end": "latest",
            "style": "ticks",
            "req_id": 2
        },
        "history"
    )

    history = response.get("history", {})

    times = history.get("times", [])
    prices = history.get("prices", [])

    if not times or not prices:

        raise Exception("Historique Deriv vide")

    ticks = [

        (int(t), float(p))

        for t, p in zip(times, prices)

    ]

    print("Ticks reçus :", len(ticks))

    return ticks


# ==================================================
# SAVE TICKS
# ==================================================

def save_ticks(new_ticks):

    old = []

    if os.path.exists(TICK_FILE):

        with open(TICK_FILE, newline="") as f:

            reader = csv.DictReader(f)

            for row in reader:

                old.append((
                    int(row["time"]),
                    float(row["price"])
                ))

    # Fusion sans écraser tous les ticks
    # ayant la même seconde.

    combined = old + new_ticks

    combined = list(dict.fromkeys(combined))

    combined.sort(key=lambda x: x[0])

    combined = combined[-MAX_TICKS:]

    with open(TICK_FILE, "w", newline="") as f:

        writer = csv.writer(f)

        writer.writerow(["time", "price"])

        writer.writerows(combined)

    print("Ticks sauvegardés :", len(combined))


# ==================================================
# LOAD TICKS
# ==================================================

def load_ticks():

    ticks = []

    with open(TICK_FILE, newline="") as f:

        reader = csv.DictReader(f)

        for row in reader:

            ticks.append((
                int(row["time"]),
                float(row["price"])
            ))

    return sorted(ticks, key=lambda x: x[0])


# ==================================================
# BUILD M1 CANDLES
# ==================================================

def build_candles(ticks):

    grouped = defaultdict(list)

    for timestamp, price in ticks:

        grouped[timestamp // 60].append(price)

    candles = []

    current_minute = int(time.time()) // 60

    for minute in sorted(grouped):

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


# ==================================================
# RSI
# ==================================================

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


# ==================================================
# MICROSCOPIC FEATURES
# ==================================================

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

    net = abs(ticks[-1] - ticks[0]) if ticks else 0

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


# ==================================================
# NORMALIZATION
# ==================================================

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


# ==================================================
# KNN PREDICTION
# ==================================================

def predict_next(candles):

    if len(candles) < 80:

        raise Exception("Historique insuffisant : 80 M1 minimum")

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

        next_candle = candles[i + 1]

        if next_candle["close"] == next_candle["open"]:
            continue

        label = int(
            next_candle["close"] > next_candle["open"]
        )

        features.append(vector)

        labels.append(label)

    if len(features) < 30:

        raise Exception("Échantillons insuffisants")

    target = extract_features(
        candles[-1],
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

    nearest = sorted(distances)[:K_NEIGHBORS]

    votes_up = sum(label for _, label in nearest)

    votes_down = len(nearest) - votes_up

    print("Historique :", len(features))

    print("Voisins :", len(nearest))

    print("Votes UP :", votes_up)

    print("Votes DOWN :", votes_down)

    if votes_up == votes_down:

        raise Exception("Prédiction incertaine")

    if votes_up > votes_down:

        return "⬆️"

    return "⬇️"


# ==================================================
# ANALYSE
# ==================================================

def analyze():

    print("================================")

    print("ANALYSE MICROSCOPIQUE BOOM1000")

    print("================================")

    ticks = load_ticks()

    candles = build_candles(ticks)

    print("Ticks :", len(ticks))

    print("Bougies M1 :", len(candles))

    if len(candles) < 80:

        raise Exception(
            f"Seulement {len(candles)} bougies M1 disponibles"
        )

    direction = predict_next(candles)

    print("SIGNAL :", direction)

    send_message(direction)


# ==================================================
# PROCESS TELEGRAM
# ==================================================

def process_updates():

    state = load_state()

    print("Vérification des demandes Telegram...")

    result = telegram("getUpdates", {

        "offset": state["offset"],

        "timeout": 0,

        "allowed_updates": ["callback_query"]

    })

    updates = result.get("result", [])

    print("Demandes reçues :", len(updates))

    for update in updates:

        state["offset"] = update["update_id"] + 1

        callback = update.get("callback_query")

        if not callback:
            continue

        telegram("answerCallbackQuery", {

            "callback_query_id": callback["id"]

        })

        chat = str(
            callback["message"]["chat"]["id"]
        )

        if chat != str(CHAT_ID):
            continue

        if callback.get("data") == "analyse":

            print("Clic ANALYSE détecté")

            try:

                analyze()

            except Exception as error:

                print("ERREUR ANALYSE :", error)

                send_message("⚠️ Données insuffisantes ou erreur d'analyse.")

    save_state(state)


# ==================================================
# MAIN
# ==================================================

def main():

    print("================================")

    print("BOOM1000 MICROSCOPIC BOT")

    print("================================")

    if not BOT_TOKEN or not CHAT_ID:

        raise Exception("Secrets Telegram manquants")

    state = load_state()

    # Créer le bouton s'il n'existe pas dans l'état.

    if not state.get("button_message_id"):

        state["button_message_id"] = create_button()

        save_state(state)

    # Récupération des ticks.

    ticks = get_ticks()

    if not ticks:

        raise Exception("Aucun tick reçu")

    # Sauvegarde historique.

    save_ticks(ticks)

    # Traitement des clics.

    process_updates()

    print("WORKER TERMINÉ")


if __name__ == "__main__":

    main()