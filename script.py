import asyncio
import json
import os
import re
import urllib.parse
import urllib.request
from datetime import datetime
from zoneinfo import ZoneInfo

import websockets

WS_URL = "wss://api.roic.ai/v3.0.0/news/live/stream"

# Vérification des secrets GitHub
REQUIRED_SECRETS = [
    "ROIC_API_KEY",
    "TELEGRAM_BOT_TOKEN",
    "TELEGRAM_CHAT_ID",
]

missing = [name for name in REQUIRED_SECRETS if not os.getenv(name)]

if missing:
    raise SystemExit(
        "Secrets GitHub manquants : " + ", ".join(missing)
    )

ROIC_API_KEY = os.environ["ROIC_API_KEY"]
TELEGRAM_TOKEN = os.environ["TELEGRAM_BOT_TOKEN"]
TELEGRAM_CHAT_ID = os.environ["TELEGRAM_CHAT_ID"]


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
    "CHFJPY",
]


def contains(text, word):

    if len(word) == 3 and word.isalpha() and word.isupper():
        pattern = r"(?<![A-Z])" + re.escape(word) + r"(?![A-Z])"
    else:
        pattern = r"(?<!\w)" + re.escape(word) + r"(?!\w)"

    return re.search(pattern, text, re.IGNORECASE) is not None


def identify_currencies(text):

    return [
        currency
        for currency, words in ALIASES.items()
        if any(contains(text, word) for word in words)
    ]


def identify_explicit_pairs(text):

    return [
        pair[:3] + "/" + pair[3:]
        for pair in PAIRS
        if contains(text, pair)
    ]


def format_date(timestamp):

    try:
        dt = datetime.fromisoformat(
            str(timestamp).replace("Z", "+00:00")
        )

        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=ZoneInfo("UTC"))

        utc = dt.astimezone(ZoneInfo("UTC"))
        local = dt.astimezone(
            ZoneInfo("Indian/Antananarivo")
        )

        return (
            f"Date : {local.strftime('%d/%m/%Y')}\n"
            f"Heure Madagascar : {local.strftime('%H:%M:%S')}\n"
            f"Heure UTC : {utc.strftime('%d/%m/%Y %H:%M:%S')}"
        )

    except (TypeError, ValueError):
        return f"Date/heure invalide : {timestamp}"


def telegram_send(message):

    url = (
        f"https://api.telegram.org/"
        f"bot{TELEGRAM_TOKEN}/sendMessage"
    )

    data = urllib.parse.urlencode({
        "chat_id": TELEGRAM_CHAT_ID,
        "text": message,
        "disable_web_page_preview": "true",
    }).encode()

    request = urllib.request.Request(url, data=data)

    with urllib.request.urlopen(request, timeout=25) as response:

        result = json.loads(
            response.read().decode("utf-8")
        )

    if not result.get("ok"):
        raise RuntimeError("Réponse Telegram invalide.")

    return result


async def send_telegram(message):

    return await asyncio.to_thread(
        telegram_send,
        message
    )


async def process_news(data):

    if not isinstance(data, dict):
        print("News ignorée : données invalides.")
        return

    news_text = str(data.get("text") or "").strip()

    news_id = data.get("id", "Non fourni")
    category = data.get("category", "Non précisée")
    published = data.get("published_at")

    if not news_text:

        print(f"News {news_id} ignorée : texte vide.")
        return

    currencies = identify_currencies(news_text)

    explicit_pairs = identify_explicit_pairs(news_text)

    # Paires candidates : association indicative uniquement.
    candidates = []

    for pair in PAIRS:

        base = pair[:3]
        quote = pair[3:]

        if base in currencies or quote in currencies:

            candidates.append(
                base + "/" + quote
            )

    message = (
        "📰 NOUVELLE ACTUALITÉ ROIC AI\n\n"

        f"📄 TEXTE ORIGINAL :\n"
        f"{news_text}\n\n"

        f"📅 {format_date(published)}\n\n"

        f"💱 DEVISES DÉTECTÉES :\n"
        f"{', '.join(currencies) if currencies else 'Aucune devise Forex identifiée'}\n\n"

        f"🎯 PAIRES EXPLICITEMENT CITÉES :\n"
        f"{', '.join(explicit_pairs) if explicit_pairs else 'Aucune paire explicitement citée'}\n\n"

        f"📋 PAIRES POTENTIELLEMENT CONCERNÉES :\n"
        f"{', '.join(candidates) if candidates else 'Non déterminées'}\n\n"

        f"📌 Catégorie : {category}\n"
        f"📡 Source : ROIC AI\n"
        f"🆔 ID : {news_id}\n\n"

        "ℹ️ Les paires potentielles sont indicatives "
        "et ne sont pas confirmées par la source.\n"
        "Aucun signal BUY/SELL."
    )

    try:

        await send_telegram(message)

        print(
            f"[TELEGRAM OK] News {news_id} envoyée."
        )

    except Exception as error:

        print(
            f"[TELEGRAM ERREUR] "
            f"{type(error).__name__}: {error}"
        )

        raise


async def main():

    delay = 5
    seen = set()

    # Test Telegram au démarrage
    try:

        await send_telegram(
            "✅ BOT NEWS MONITOR DÉMARRÉ\n\n"
            "Telegram fonctionne.\n"
            "Connexion ROIC AI en cours.\n\n"
            "Aucun trade automatique.\n"
            "Aucun signal BUY/SELL."
        )

        print("[TELEGRAM OK] Message de démarrage envoyé.")

    except Exception as error:

        print(
            f"[TELEGRAM ERREUR] "
            f"{type(error).__name__}: {error}"
        )

        raise

    while True:

        try:

            print("[ROIC] Tentative de connexion...")

            async with websockets.connect(
                WS_URL,
                additional_headers={
                    "Authorization": f"Bearer {ROIC_API_KEY}"
                },
                ping_interval=20,
                ping_timeout=20,
                open_timeout=30
            ) as socket:

                print(
                    "[ROIC OK] Connexion établie. "
                    "En attente des actualités."
                )

                await send_telegram(
                    "🟢 Connexion au flux ROIC AI établie."
                )

                delay = 5

                async for raw_message in socket:

                    try:

                        frame = json.loads(raw_message)

                    except json.JSONDecodeError:

                        print("[ROIC] JSON invalide.")
                        continue

                    if not isinstance(frame, dict):

                        print("[ROIC] Format inattendu.")
                        continue

                    frame_type = frame.get(
                        "type",
                        "type non précisé"
                    )

                    if frame_type != "news":

                        print(
                            f"[ROIC] Trame reçue : {frame_type}"
                        )

                        continue

                    data = frame.get("data", {})

                    if not isinstance(data, dict):

                        print("[ROIC] Données news invalides.")
                        continue

                    news_id = data.get("id")

                    if news_id is not None:

                        if str(news_id) in seen:

                            print(
                                f"[ROIC] Doublon ignoré : {news_id}"
                            )

                            continue

                        seen.add(str(news_id))

                        if len(seen) > 5000:

                            seen.clear()
                            seen.add(str(news_id))

                    print(
                        f"[ROIC NEWS] Actualité reçue : {news_id}"
                    )

                    await process_news(data)

        except asyncio.CancelledError:

            raise

        except Exception as error:

            print(
                f"[ERREUR CONNEXION/FLUX] "
                f"{type(error).__name__}: {error}"
            )

            print(
                f"[ROIC] Reconnexion dans {delay} secondes."
            )

            await asyncio.sleep(delay)

            delay = min(delay * 2, 60)


if __name__ == "__main__":

    print("[DÉMARRAGE] Vérification des secrets terminée.")

    asyncio.run(main())