import asyncio
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

import websockets

ROIC_API_KEY = os.environ["ROIC_API_KEY"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]

WS_URL = "wss://api.roic.ai/v3.0.0/news/live/stream"

ALIASES = {
    "USD": ["USD", "US dollar", "Federal Reserve", "Fed", "United States"],
    "EUR": ["EUR", "Euro", "Eurozone", "ECB", "European Central Bank"],
    "GBP": ["GBP", "British pound", "Bank of England", "BoE", "sterling"],
    "JPY": ["JPY", "Japanese yen", "Bank of Japan", "BoJ"],
    "CHF": ["CHF", "Swiss franc", "Switzerland", "SNB"],
    "CAD": ["CAD", "Canadian dollar", "Canada", "Bank of Canada"],
    "AUD": ["AUD", "Australian dollar", "Australia", "RBA"],
    "NZD": ["NZD", "New Zealand dollar", "New Zealand", "RBNZ"],
}

PAIRS = [
    "EURUSD", "GBPUSD", "USDJPY", "USDCHF",
    "USDCAD", "AUDUSD", "NZDUSD",
    "EURGBP", "EURJPY", "EURCHF", "EURCAD",
    "EURAUD", "EURNZD", "GBPJPY", "GBPCHF",
    "GBPCAD", "GBPAUD", "GBPNZD", "AUDJPY",
    "AUDCAD", "AUDCHF", "AUDNZD", "CADJPY",
    "CADCHF", "NZDJPY", "NZDCAD", "NZDCHF",
    "CHFJPY"
]

def contains(text, word):
    return re.search(
        r"(?<![A-Z])" + re.escape(word) + r"(?![A-Z])",
        text,
        re.IGNORECASE
    ) is not None


def identify_currencies(text):
    found = []

    for currency, words in ALIASES.items():
        if any(contains(text, word) for word in words):
            found.append(currency)

    return found


def identify_explicit_pairs(text):
    found = []

    for pair in PAIRS:
        if contains(text, pair):
            found.append(pair[:3] + "/" + pair[3:])

    return found


def format_date(timestamp):
    dt = datetime.fromisoformat(timestamp.replace("Z", "+00:00"))

    utc = dt.astimezone(ZoneInfo("UTC"))
    local = dt.astimezone(ZoneInfo("Indian/Antananarivo"))

    return (
        f"Date : {local.strftime('%d/%m/%Y')}\n"
        f"Heure Madagascar : {local.strftime('%H:%M:%S')}\n"
        f"Heure UTC : {utc.strftime('%H:%M:%S')}"
    )


def telegram_send(message):
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"

    data = urllib.parse.urlencode({
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message
    }).encode()

    request = urllib.request.Request(url, data=data)

    with urllib.request.urlopen(request, timeout=20) as response:
        return response.read()


async def process_news(data):
    text = data.get("text", "").strip()
    news_id = data.get("id", "Non fourni")
    category = data.get("category", "Non précisée")
    published = data.get("published_at")

    if not text or not published:
        print("News ignorée : informations incomplètes.")
        return

    currencies = identify_currencies(text)
    explicit_pairs = identify_explicit_pairs(text)

    if not currencies and not explicit_pairs:
        return

    # Paires candidates : association possible, pas une certitude.
    candidates = []

    for pair in PAIRS:
        base, quote = pair[:3], pair[3:]

        if base in currencies or quote in currencies:
            candidates.append(base + "/" + quote)

    message = (
        "🚨 NEWS DETECTED\n\n"
        f"📰 NEWS EXACTE :\n{text}\n\n"
        f"📅 {format_date(published)}\n\n"
        f"💱 DEVISES IDENTIFIÉES :\n"
        f"{', '.join(currencies) if currencies else 'Non identifiées'}\n\n"
        f"🎯 PAIRES EXPLICITEMENT CITÉES :\n"
        f"{', '.join(explicit_pairs) if explicit_pairs else 'Aucune'}\n\n"
        f"📋 PAIRES POTENTIELLEMENT CONCERNÉES :\n"
        f"{', '.join(candidates) if candidates else 'Non déterminées'}\n\n"
        f"📌 Catégorie : {category}\n"
        f"📡 Source : ROIC AI\n"
        f"🆔 ID : {news_id}\n\n"
        "ℹ️ Les paires potentielles ne sont pas "
        "des associations confirmées par la source."
    )

    await asyncio.to_thread(telegram_send, message)
    print("Notification envoyée :", news_id)


async def main():
    seen = set()
    delay = 5

    while True:
        try:
            print("Connexion à ROIC AI...")

            async with websockets.connect(
                WS_URL,
                additional_headers={
                    "Authorization": f"Bearer {ROIC_API_KEY}"
                },
                ping_interval=20,
                ping_timeout=20
            ) as socket:

                print("Connexion établie.")
                delay = 5

                async for message in socket:
                    frame = json.loads(message)

                    if frame.get("type") != "news":
                        continue

                    data = frame.get("data", {})
                    news_id = data.get("id")

                    if news_id and news_id in seen:
                        continue

                    if news_id:
                        seen.add(news_id)

                    await process_news(data)

                    if len(seen) > 5000:
                        seen.clear()

        except Exception as error:
            print("Erreur :", error)
            print(f"Reconnexion dans {delay} secondes...")
            await asyncio.sleep(delay)
            delay = min(delay * 2, 60)


if __name__ == "__main__":
    asyncio.run(main())