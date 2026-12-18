import os
import json
import time
import re
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

# ==========================================

CONFIGURATION

# ==========================================

MARKETAUX_API_KEY = os.getenv("MARKETAUX_API_KEY")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

API_URL = "https://api.marketaux.com/v1/news/all"
TELEGRAM_URL = "https://api.telegram.org/bot"

LIMIT = 3
POLL_INTERVAL = 3600
MADAGASCAR_TZ = ZoneInfo("Indian/Antananarivo")

CURRENCIES = [
"USD", "EUR", "GBP", "JPY",
"CHF", "CAD", "AUD", "NZD"
]

# ==========================================

VERIFICATION

# ==========================================

def check_config():
missing = []

if not MARKETAUX_API_KEY:
    missing.append("MARKETAUX_API_KEY")

if not TELEGRAM_BOT_TOKEN:
    missing.append("TELEGRAM_BOT_TOKEN")

if not TELEGRAM_CHAT_ID:
    missing.append("TELEGRAM_CHAT_ID")

if missing:
    raise RuntimeError(
        "Secrets GitHub manquants : " + ", ".join(missing)
    )

# ==========================================

TELEGRAM

# ==========================================

def telegram_send(message):

url = TELEGRAM_URL + TELEGRAM_BOT_TOKEN + "/sendMessage"

payload = {
    "chat_id": TELEGRAM_CHAT_ID,
    "text": message,
    "disable_web_page_preview": True
}

data = urllib.parse.urlencode(payload).encode("utf-8")

request = urllib.request.Request(
    url,
    data=data,
    method="POST"
)

try:
    with urllib.request.urlopen(request, timeout=30) as response:
        result = json.loads(response.read().decode("utf-8"))

        if not result.get("ok"):
            print("[TELEGRAM] Erreur :", result)

        return result.get("ok", False)

except Exception as error:
    print("[TELEGRAM] Erreur :", str(error))
    return False

def telegram_long_message(message):
# Telegram limite un message à environ 4096 caractères.
max_length = 3800

while len(message) > max_length:
    cut = message.rfind("\n", 0, max_length)

    if cut <= 0:
        cut = max_length

    telegram_send(message[:cut])
    message = message[cut:].lstrip()

if message:
    telegram_send(message)

# ==========================================

MARKET AUX API

# ==========================================

def get_news():

now = datetime.now(timezone.utc)

# Fenêtre de récupération : dernières 60 minutes.
published_after = (
    now - timedelta(minutes=60)
).strftime("%Y-%m-%dT%H:%M")

params = {
    "api_token": MARKETAUX_API_KEY,
    "limit": LIMIT,
    "language": "en,fr",
    "published_after": published_after,
    "group_similar": "true"
}

url = API_URL + "?" + urllib.parse.urlencode(params)

request = urllib.request.Request(
    url,
    headers={"User-Agent": "MarketauxTelegramMonitor/1.0"}
)

with urllib.request.urlopen(request, timeout=40) as response:
    result = json.loads(response.read().decode("utf-8"))

if not isinstance(result, dict):
    raise ValueError("Réponse API invalide")

if "error" in result:
    raise RuntimeError(str(result["error"]))

return result.get("data", [])

# ==========================================

DATE

# ==========================================

def format_date(date_string):

if not date_string:
    return "Date inconnue"

try:
    date = datetime.fromisoformat(
        date_string.replace("Z", "+00:00")
    )

    if date.tzinfo is None:
        date = date.replace(tzinfo=timezone.utc)

    utc_date = date.astimezone(timezone.utc)
    local_date = utc_date.astimezone(MADAGASCAR_TZ)

    return (
        f"UTC : {utc_date.strftime('%d/%m/%Y %H:%M:%S')}\n"
        f"Madagascar : {local_date.strftime('%d/%m/%Y %H:%M:%S')}"
    )

except Exception:
    return date_string

# ==========================================

DEVISES ET PAIRES

# ==========================================

def find_currencies(text):

found = set()

upper_text = text.upper()

for currency in CURRENCIES:
    pattern = r"\b" + currency + r"\b"

    if re.search(pattern, upper_text):
        found.add(currency)

return sorted(found)

def find_explicit_pairs(text):

upper_text = text.upper()

pattern = (
    r"\b("
    + "|".join(CURRENCIES)
    + r")\s*[/\-]\s*("
    + "|".join(CURRENCIES)
    + r")\b"
)

matches = re.findall(pattern, upper_text)

return sorted(set(
    first + "/" + second
    for first, second in matches
    if first != second
))

def candidate_pairs(currencies):

candidates = []

for first in currencies:
    for second in currencies:
        if first != second:
            candidates.append(first + "/" + second)

return candidates[:20]

# ==========================================

FORMAT NEWS

# ==========================================

def format_news(news):

title = news.get("title") or "Sans titre"
description = news.get("description") or ""
snippet = news.get("snippet") or ""

published = news.get("published_at")
source = news.get("source") or "Source inconnue"

uuid = news.get("uuid") or "ID indisponible"
article_url = news.get("url") or ""

full_text = " ".join([
    title,
    description,
    snippet
])

currencies = find_currencies(full_text)
explicit_pairs = find_explicit_pairs(full_text)

entities = news.get("entities") or []

entity_lines = []

for entity in entities[:10]:

    symbol = entity.get("symbol") or "?"
    name = entity.get("name") or "Inconnu"
    entity_type = entity.get("type") or "Inconnu"

    entity_lines.append(
        f"• {name} ({symbol}) — {entity_type}"
    )

if not entity_lines:
    entity_text = "Aucune entité identifiée."
else:
    entity_text = "\n".join(entity_lines)

if currencies:
    currency_text = ", ".join(currencies)
    candidates = candidate_pairs(currencies)

    candidate_text = ", ".join(candidates)

else:
    currency_text = "Aucune devise détectée."
    candidate_text = "Aucune paire candidate."

if explicit_pairs:
    explicit_text = ", ".join(explicit_pairs)
else:
    explicit_text = "Aucune paire explicitement citée."

message = f"""

📰 ACTUALITÉ FINANCIÈRE

📌 TITRE
{title}

📝 DESCRIPTION
{description or "Non fournie."}

📄 EXTRAIT DISPONIBLE
{snippet or "Non fourni."}

🌍 SOURCE
{source}

🕒 PUBLICATION
{format_date(published)}

🏷️ CATÉGORIE
Actualité financière (catégorie non fournie par Marketaux)

💱 DEVISES DÉTECTÉES
{currency_text}

📊 PAIRES EXPLICITEMENT CITÉES
{explicit_text}

🔎 PAIRES CANDIDATES
{candidate_text}

⚠️ Les paires candidates sont des déductions indicatives.
Elles ne sont pas confirmées par l'article.

🏢 ENTITÉS IDENTIFIÉES
{entity_text}

🆔 ID
{uuid}

🔗 ARTICLE
{article_url}

━━━━━━━━━━━━━━━━━━
Source des données : Marketaux
Aucun signal BUY/SELL généré.
""".strip()

return message

# ==========================================

MAIN

# ==========================================

def main():

check_config()

print("[BOT] Démarrage Marketaux Telegram")

telegram_send(
    "✅ BOT MARKETaux DÉMARRÉ\n"
    "Telegram fonctionne.\n"
    "Connexion à Marketaux en cours."
)

seen_ids = set()

while True:

    try:

        print("[MARKETAUX] Récupération des actualités...")

        news_list = get_news()

        print(
            f"[MARKETAUX] "
            f"{len(news_list)} actualité(s) reçue(s)."
        )

        for news in news_list:

            news_id = news.get("uuid")

            if not news_id:
                continue

            if news_id in seen_ids:
                continue

            message = format_news(news)

            telegram_long_message(message)

            seen_ids.add(news_id)

            print("[NEWS] Envoyée :", news_id)

        # Limite la mémoire utilisée.
        if len(seen_ids) > 500:
            seen_ids.clear()

    except urllib.error.HTTPError as error:

        print(
            "[API HTTP ERROR]",
            error.code,
            error.reason
        )

        try:
            print(error.read().decode("utf-8")[:1000])
        except Exception:
            pass

    except Exception as error:

        print("[ERREUR]", str(error))

    print(
        f"[BOT] Prochaine vérification dans "
        f"{POLL_INTERVAL // 60} minutes."
    )

    time.sleep(POLL_INTERVAL)

if name == "main":
main()