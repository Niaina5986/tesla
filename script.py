# ==================================================
# MARKETaux NEWS -> TELEGRAM
# ==================================================

import os
import re
import html
import json
import urllib.parse
import urllib.request
import urllib.error

from datetime import datetime, timezone
from zoneinfo import ZoneInfo


# ==================================================
# CONFIGURATION
# ==================================================

API_URL = "https://api.marketaux.com/v1/news/all"

API_KEY = os.getenv("MARKETAUX_API_KEY", "").strip()
BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "").strip()

NEWS_LIMIT = 3
NEWS_LANGUAGE = "en,fr"

MADAGASCAR_TZ = ZoneInfo("Indian/Antananarivo")


# ==================================================
# DEVISES
# ==================================================

CURRENCIES = {
    "USD": ["USD", "US dollar", "US dollars"],
    "EUR": ["EUR", "euro", "euros"],
    "GBP": ["GBP", "British pound", "pound sterling"],
    "JPY": ["JPY", "Japanese yen", "yen"],
    "CHF": ["CHF", "Swiss franc"],
    "CAD": ["CAD", "Canadian dollar"],
    "AUD": ["AUD", "Australian dollar"],
    "NZD": ["NZD", "New Zealand dollar"],
    "CNY": ["CNY", "Chinese yuan", "renminbi", "yuan"],
}


# ==================================================
# VERIFICATION CONFIGURATION
# ==================================================

def check_config():

    missing = []

    if not API_KEY:
        missing.append("MARKETAUX_API_KEY")

    if not BOT_TOKEN:
        missing.append("TELEGRAM_BOT_TOKEN")

    if not CHAT_ID:
        missing.append("TELEGRAM_CHAT_ID")

    if missing:
        print("Secrets manquants :", ", ".join(missing))
        return False

    return True


# ==================================================
# RECUPERATION DES ACTUALITES
# ==================================================

def get_news():

    params = {
        "api_token": API_KEY,
        "limit": NEWS_LIMIT,
        "language": NEWS_LANGUAGE,
        "group_similar": "true",
    }

    url = API_URL + "?" + urllib.parse.urlencode(params)

    request = urllib.request.Request(
        url,
        headers={"User-Agent": "MarketauxTelegramBot/1.0"}
    )

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))

        articles = result.get("data", [])

        print("Actualites recues :", len(articles))

        return articles if isinstance(articles, list) else []

    except urllib.error.HTTPError as error:
        print("Erreur Marketaux HTTP :", error.code)
    except urllib.error.URLError as error:
        print("Erreur connexion :", error.reason)
    except (json.JSONDecodeError, TimeoutError) as error:
        print("Erreur lecture actualites :", error)

    return []


# ==================================================
# FORMATAGE DES DATES
# ==================================================

def format_date(value):

    if not value:
        return "Date non fournie"

    try:
        date = datetime.fromisoformat(
            str(value).replace("Z", "+00:00")
        )

        if date.tzinfo is None:
            date = date.replace(tzinfo=timezone.utc)

        utc_date = date.astimezone(timezone.utc)
        local_date = date.astimezone(MADAGASCAR_TZ)

        return (
            f"UTC : {utc_date:%d/%m/%Y %H:%M}\n"
            f"Madagascar : {local_date:%d/%m/%Y %H:%M}"
        )

    except (ValueError, TypeError):
        return str(value)


# ==================================================
# DETECTION DES DEVISES
# ==================================================

def find_currencies(text):

    found = set()

    for code, aliases in CURRENCIES.items():

        for alias in aliases:

            if alias == code:
                pattern = r"(?<![A-Z])" + code + r"(?![A-Z])"
                match = re.search(pattern, text, re.IGNORECASE)
            else:
                pattern = r"(?<!\w)" + re.escape(alias) + r"(?!\w)"
                match = re.search(pattern, text, re.IGNORECASE)

            if match:
                found.add(code)
                break

    return sorted(found)


# ==================================================
# DETECTION DES PAIRES EXPLICITES
# ==================================================

def find_explicit_pairs(text):

    pairs = set()

    codes = "|".join(CURRENCIES.keys())

    patterns = [
        rf"(?<![A-Z])({codes})\s*[/\-]\s*({codes})(?![A-Z])",
        rf"(?<![A-Z])({codes})\s+({codes})(?![A-Z])",
        rf"(?<![A-Z])({codes})({codes})(?![A-Z])",
    ]

    for pattern in patterns:

        matches = re.finditer(pattern, text, re.IGNORECASE)

        for match in matches:

            base = match.group(1).upper()
            quote = match.group(2).upper()

            if base != quote:
                pairs.add(f"{base}/{quote}")

    return sorted(pairs)


# ==================================================
# PAIRES CANDIDATES
# ==================================================

def candidate_pairs(currencies, explicit_pairs):

    candidates = set()

    for i in range(len(currencies)):

        for j in range(i + 1, len(currencies)):

            pair = f"{currencies[i]}/{currencies[j]}"
            reverse = f"{currencies[j]}/{currencies[i]}"

            if pair not in explicit_pairs and reverse not in explicit_pairs:
                candidates.add(pair)

    return sorted(candidates)


# ==================================================
# ENVOI TELEGRAM
# ==================================================

def telegram_send(message):

    url = f"https://api.telegram.org/bot{BOT_TOKEN}/sendMessage"

    data = urllib.parse.urlencode({
        "chat_id": CHAT_ID,
        "text": message,
        "parse_mode": "HTML",
        "disable_web_page_preview": "true",
    }).encode("utf-8")

    request = urllib.request.Request(url, data=data)

    try:
        with urllib.request.urlopen(request, timeout=30) as response:
            result = json.loads(response.read().decode("utf-8"))

        if result.get("ok"):
            return True

        print("Erreur Telegram :", result)

    except (urllib.error.HTTPError, urllib.error.URLError, TimeoutError) as error:
        print("Erreur Telegram :", error)

    return False


# ==================================================
# ENVOI DES LONGS MESSAGES
# ==================================================

def telegram_long_message(message):

    chunks = []

    while len(message) > 3800:

        position = message.rfind("\n", 0, 3800)

        if position <= 0:
            position = 3800

        chunks.append(message[:position])
        message = message[position:].lstrip("\n")

    if message:
        chunks.append(message)

    success = True

    for chunk in chunks:

        if not telegram_send(chunk):
            success = False

    return success


# ==================================================
# FORMATAGE DES ACTUALITES
# ==================================================

def format_news(article):

    title = article.get("title") or "Titre non fourni"

    description = (
        article.get("description")
        or article.get("snippet")
        or "Description non fournie"
    )

    source = article.get("source") or "Source non fournie"

    date = format_date(article.get("published_at"))

    article_id = article.get("uuid") or article.get("id") or "Non fourni"

    article_url = article.get("url") or ""

    entities = article.get("entities") or []

    entity_names = []
    tickers = []

    for entity in entities:

        if not isinstance(entity, dict):
            continue

        name = entity.get("name")
        symbol = entity.get("symbol")

        if name and symbol:
            entity_names.append(f"{name} ({symbol})")
        elif name:
            entity_names.append(name)
        elif symbol:
            entity_names.append(symbol)

        if symbol:
            tickers.append(symbol)

    full_text = " ".join([
        str(title),
        str(description),
        " ".join(entity_names),
        " ".join(tickers),
    ])

    currencies = find_currencies(full_text)

    explicit_pairs = find_explicit_pairs(full_text)

    inferred_pairs = candidate_pairs(
        currencies,
        explicit_pairs
    )

    message = (
        "📰 <b>ACTUALITE FINANCIERE</b>\n\n"
        f"<b>Titre :</b> {html.escape(str(title))}\n\n"
        f"<b>Description :</b> {html.escape(str(description))}\n\n"
        f"<b>Source :</b> {html.escape(str(source))}\n"
        f"<b>Publication :</b>\n{html.escape(date)}\n"
        f"<b>ID :</b> {html.escape(str(article_id))}\n"
    )

    if entity_names:

        message += "\n<b>Entites / tickers :</b>\n"

        for name in entity_names[:10]:
            message += f"• {html.escape(name)}\n"

    message += "\n<b>Devises detectees :</b> "

    message += ", ".join(currencies) if currencies else "Aucune"

    message += "\n<b>Paires explicitement mentionnees :</b> "

    message += ", ".join(explicit_pairs) if explicit_pairs else "Aucune"

    if inferred_pairs:

        message += (
            "\n<b>Paires candidates (deduites) :</b> "
            + ", ".join(inferred_pairs)
        )

    if article_url:

        safe_url = html.escape(str(article_url), quote=True)

        message += (
            f'\n\n<a href="{safe_url}">Lire l article</a>'
        )

    return message


# ==================================================
# PROGRAMME PRINCIPAL
# ==================================================

def main():

    print("Demarrage Marketaux Telegram...")

    if not check_config():
        return

    articles = get_news()

    if not articles:
        print("Aucune actualite recue.")
        return

    sent = 0

    for article in articles:

        if not isinstance(article, dict):
            continue

        message = format_news(article)

        if telegram_long_message(message):

            sent += 1

            print("Article envoye :", article.get("uuid", "ID inconnu"))

        else:

            print("Echec envoi :", article.get("uuid", "ID inconnu"))

    print(f"Termine : {sent}/{len(articles)} articles envoyes.")


# ==================================================
# POINT D'ENTREE
# ==================================================

if __name__ == "__main__":
    main()