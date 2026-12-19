# ==================================================
# MARKETaux FOREX + ECONOMIE -> TELEGRAM
# ==================================================

import os
import re
import json
import html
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
SEEN_FILE = "seen_ids.json"
MAX_SAVED_IDS = 2000

MADAGASCAR_TZ = ZoneInfo("Indian/Antananarivo")

SEARCH_QUERY = (
    '"forex" | "foreign exchange" | "currency" | '
    '"exchange rate" | "Federal Reserve" | "central bank" | '
    '"European Central Bank" | "Bank of Japan" | '
    '"Bank of England" | "interest rate" | inflation | '
    'CPI | PCE | NFP | payrolls | unemployment | GDP | '
    '"monetary policy" | "rate decision" | "US dollar" | '
    'euro | "Japanese yen" | "British pound" | "bond yields"'
)

CURRENCY_ALIASES = {
    "USD": ["US dollar", "U.S. dollar", "dollars", "dollar"],
    "EUR": ["euro", "euros"],
    "GBP": ["British pound", "pound sterling", "pounds"],
    "JPY": ["Japanese yen", "yen"],
    "CHF": ["Swiss franc", "Swiss francs"],
    "CAD": ["Canadian dollar", "Canadian dollars"],
    "AUD": ["Australian dollar", "Australian dollars"],
    "NZD": ["New Zealand dollar", "New Zealand dollars"],
    "CNY": ["Chinese yuan", "yuan", "renminbi"],
    "INR": ["Indian rupee", "rupee", "rupees"],
}


# ==================================================
# VERIFICATION
# ==================================================

def check_config():

    missing = []

    for name, value in [
        ("MARKETAUX_API_KEY", API_KEY),
        ("TELEGRAM_BOT_TOKEN", BOT_TOKEN),
        ("TELEGRAM_CHAT_ID", CHAT_ID),
    ]:
        if not value:
            missing.append(name)

    if missing:
        print("Secrets manquants :", ", ".join(missing))
        return False

    return True


# ==================================================
# MEMOIRE DES ARTICLES DEJA ENVOYES
# ==================================================

def load_seen_ids():

    try:
        with open(SEEN_FILE, "r", encoding="utf-8") as file:
            data = json.load(file)

        if isinstance(data, list):
            return set(str(item) for item in data)

    except FileNotFoundError:
        pass
    except (OSError, json.JSONDecodeError) as error:
        print("Erreur historique :", error)

    return set()


def save_seen_ids(seen_ids):

    try:
        saved = sorted(seen_ids)[-MAX_SAVED_IDS:]

        with open(SEEN_FILE, "w", encoding="utf-8") as file:
            json.dump(saved, file, indent=2)

        print("Historique sauvegarde.")

    except OSError as error:
        print("Erreur sauvegarde :", error)


# ==================================================
# RECUPERATION DES ACTUALITES
# ==================================================

def get_news():

    params = {
        "api_token": API_KEY,
        "limit": NEWS_LIMIT,
        "language": NEWS_LANGUAGE,
        "group_similar": "true",
        "search": SEARCH_QUERY,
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

        print("Articles recus :", len(articles))

        return articles if isinstance(articles, list) else []

    except urllib.error.HTTPError as error:
        print("Erreur Marketaux HTTP :", error.code)
    except (urllib.error.URLError, TimeoutError, json.JSONDecodeError) as error:
        print("Erreur Marketaux :", error)

    return []


# ==================================================
# DATES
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

        utc = date.astimezone(timezone.utc)
        local = date.astimezone(MADAGASCAR_TZ)

        return (
            f"UTC : {utc:%d/%m/%Y %H:%M}\n"
            f"Madagascar : {local:%d/%m/%Y %H:%M}"
        )

    except (ValueError, TypeError):
        return str(value)


# ==================================================
# DETECTION DES DEVISES
# ==================================================

def find_currencies(text):

    found = set()
    upper = text.upper()
    lower = text.lower()

    codes = [
        "USD", "EUR", "GBP", "JPY", "CHF",
        "CAD", "AUD", "NZD", "CNY", "INR"
    ]

    for code in codes:
        if re.search(rf"(?<![A-Z]){code}(?![A-Z])", upper):
            found.add(code)

    for code, aliases in CURRENCY_ALIASES.items():

        for alias in aliases:

            pattern = r"(?<!\w)" + re.escape(alias.lower()) + r"(?!\w)"

            if re.search(pattern, lower):
                found.add(code)
                break

    return sorted(found)


# ==================================================
# DETECTION DES PAIRES EXPLICITES
# ==================================================

def find_explicit_pairs(text):

    codes = "USD|EUR|GBP|JPY|CHF|CAD|AUD|NZD|CNY|INR"

    pattern = (
        rf"(?<![A-Z])({codes})\s*[/\-]\s*"
        rf"({codes})(?![A-Z])"
    )

    pairs = set()

    for match in re.finditer(pattern, text.upper()):

        base = match.group(1)
        quote = match.group(2)

        if base != quote:
            pairs.add(f"{base}/{quote}")

    return sorted(pairs)


# ==================================================
# PAIRES CANDIDATES
# ==================================================

def candidate_pairs(currencies, explicit_pairs):

    candidates = set()

    for index, first in enumerate(currencies):

        for second in currencies[index + 1:]:

            pair = f"{first}/{second}"
            reverse = f"{second}/{first}"

            if pair not in explicit_pairs and reverse not in explicit_pairs:
                candidates.add(pair)

    return sorted(candidates)


# ==================================================
# CLASSIFICATION FOREX / ECONOMIE
# ==================================================

def classify_article(article):

    title = str(article.get("title") or "")
    description = str(
        article.get("description")
        or article.get("snippet")
        or ""
    )

    text = f"{title} {description}".lower()

    forex_terms = [
        "forex", "foreign exchange", "currency",
        "currencies", "exchange rate", "us dollar",
        "euro", "yen", "pound sterling",
        "fx market", "currency market"
    ]

    economic_terms = [
        "federal reserve", "fed ", "fed's",
        "central bank", "european central bank",
        "ecb", "bank of japan", "boj",
        "bank of england", "interest rate",
        "rate decision", "inflation", "cpi",
        "pce", "nfp", "payroll", "unemployment",
        "jobs report", "gross domestic product",
        "gdp", "monetary policy", "bond yield",
        "treasury yield", "consumer prices",
        "producer prices"
    ]

    categories = []

    if any(term in text for term in forex_terms):
        categories.append("FOREX")

    if any(term in text for term in economic_terms):
        categories.append("ECONOMIE")

    if not categories:
        return None

    return " + ".join(categories)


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
# FORMATAGE DES ACTUALITES
# ==================================================

def format_news(article, category):

    title = article.get("title") or "Titre non fourni"

    description = (
        article.get("description")
        or article.get("snippet")
        or "Description non fournie"
    )

    source = article.get("source") or "Source non fournie"

    article_id = article.get("uuid") or article.get("id") or "Non fourni"

    article_url = article.get("url") or ""

    date = format_date(article.get("published_at"))

    entities = article.get("entities") or []

    names = []
    tickers = []

    for entity in entities:

        if not isinstance(entity, dict):
            continue

        name = entity.get("name")
        symbol = entity.get("symbol")

        if name and symbol:
            names.append(f"{name} ({symbol})")
        elif name:
            names.append(str(name))
        elif symbol:
            names.append(str(symbol))

        if symbol:
            tickers.append(str(symbol))

    full_text = " ".join([
        str(title),
        str(description),
        " ".join(names),
        " ".join(tickers),
    ])

    currencies = find_currencies(full_text)
    explicit = find_explicit_pairs(full_text)
    candidates = candidate_pairs(currencies, explicit)

    message = (
        f"📰 <b>ACTUALITE {html.escape(category)}</b>\n\n"
        f"<b>Titre :</b> {html.escape(str(title))}\n\n"
        f"<b>Description :</b> {html.escape(str(description))}\n\n"
        f"<b>Source :</b> {html.escape(str(source))}\n"
        f"<b>Publication :</b>\n{html.escape(date)}\n"
        f"<b>ID :</b> {html.escape(str(article_id))}\n"
    )

    if names:

        message += "\n<b>Entites / tickers :</b>\n"

        for name in names[:10]:
            message += f"• {html.escape(name)}\n"

    message += "\n<b>Devises detectees :</b> "
    message += ", ".join(currencies) if currencies else "Aucune"

    message += "\n<b>Paires explicites :</b> "
    message += ", ".join(explicit) if explicit else "Aucune"

    message += "\n<b>Paires candidates (deduites) :</b> "
    message += ", ".join(candidates) if candidates else "Aucune"

    if article_url:

        safe_url = html.escape(str(article_url), quote=True)

        message += f'\n\n<a href="{safe_url}">Lire l article</a>'

    return message


# ==================================================
# PROGRAMME PRINCIPAL
# ==================================================

def main():

    print("Demarrage du bot...")

    if not check_config():
        return

    seen_ids = load_seen_ids()
    articles = get_news()

    if not articles:
        print("Aucune actualite recue.")
        return

    sent = 0
    skipped = 0

    for article in articles:

        if not isinstance(article, dict):
            continue

        article_id = str(
            article.get("uuid") or article.get("id") or ""
        ).strip()

        if not article_id:
            skipped += 1
            continue

        if article_id in seen_ids:
            print("Doublon ignore :", article_id)
            skipped += 1
            continue

        category = classify_article(article)

        if not category:
            print("Hors sujet :", article.get("title", "Sans titre"))
            skipped += 1
            continue

        message = format_news(article, category)

        if telegram_send(message):

            seen_ids.add(article_id)
            sent += 1

            print("Article envoye :", article_id)

        else:

            print("Echec Telegram :", article_id)

    save_seen_ids(seen_ids)

    print(f"Termine : {sent} envoye(s), {skipped} ignore(s).")


# ==================================================
# POINT D'ENTREE
# ==================================================

if __name__ == "__main__":
    main()