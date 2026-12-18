import os
import re
import json
import urllib.parse
import urllib.request
import urllib.error
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

#
==========================================

1. CONFIGURATION

#
==========================================

MARKETAUX_API_KEY = os.getenv("MARKETAUX_API_KEY")
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID")

API_URL = "https://api.marketaux.com/v1/news/all"
TELEGRAM_URL = "https://api.telegram.org/bot"

LIMIT = 3
MADAGASCAR_TZ = ZoneInfo("Indian/Antananarivo")

CURRENCIES = [
"USD", "EUR", "GBP", "JPY",
"CHF", "CAD", "AUD", "NZD"
]

#
==========================================

2. VERIFICATION DES SECRETS

#
==========================================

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

#
==========================================

3. ENVOI TELEGRAM

#
==========================================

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
        result = json.loads(
            response.read().decode("utf-8")
        )

        if not result.get("ok"):
            print("[TELEGRAM] Erreur API")

        return result.get("ok", False)

except Exception as error:
    print("[TELEGRAM] Erreur :", str(error))
    return False

def telegram_long_message(message):
max_length = 3800

while len(message) > max_length:
    cut = message.rfind("\n", 0, max_length)

    if cut <= 0:
        cut = max_length

    telegram_send(message[:cut])
    message = message[cut:].lstrip()

if message:
    telegram_send(message)

#
==========================================

4. RECUPERATION DES ACTUALITES MARKETAUX

#
==========================================

def get_news():
params = {
"api_token": MARKETAUX_API_KEY,
"limit": LIMIT,
"language": "en,fr",
"group_similar": "true"
}

url = API_URL + "?" + urllib.parse.urlencode(params)

request = urllib.request.Request(
    url,
    headers={
        "User-Agent": "MarketauxTelegramMonitor/1.0"
    }
)

try:
    with urllib.request.urlopen(request, timeout=40) as response:
        result = json.loads(
            response.read().decode("utf-8")
        )

    if not isinstance(result, dict):
        raise ValueError("Réponse API invalide")

    if result.get("error"):
        raise RuntimeError(str(result["error"]))

    return result.get("data", [])

except urllib.error.HTTPError as error:
    print("[MARKETAUX HTTP]", error.code)

    try:
        print(error.read().decode("utf-8")[:1000])
    except Exception:
        pass

    raise

#
==========================================

5. CONVERSION DATE ET HEURE

#
==========================================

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
        "UTC : "
        + utc_date.strftime("%d/%m/%Y %H:%M:%S")
        + "\nMadagascar : "
        + local_date.strftime("%d/%m/%Y %H:%M:%S")
    )

except Exception:
    return date_string

#
==========================================

6. DETECTION DES DEVISES

#
==========================================

def find_currencies(text):
found = set()
upper_text = text.upper()

for currency in CURRENCIES:
    pattern = r"\b" + re.escape(currency) + r"\b"

    if re.search(pattern, upper_text):
        found.add(currency)

return sorted(found)

#
==========================================

7. DETECTION DES PAIRES EXPLICITES

#
==========================================

def find_explicit_pairs(text):
upper_text = text.upper()

currency_pattern = "|".join(CURRENCIES)

pattern = (
    r"\b("
    + currency_pattern
    + r")\s*[/\-]\s*("
    + currency_pattern
    + r")\b"
)

matches = re.findall(pattern, upper_text)

return sorted(set(
    first + "/" + second
    for first, second in matches
    if first != second
))

#
==========================================

8. GENERATION DES PAIRES CANDIDATES

#
==========================================

def candidate_pairs(currencies):
candidates = []

for first in currencies:
    for second in currencies:
        if first != second:
            candidates.append(first + "/" + second)

return candidates[:20]

==========================================

9. FORMATAGE DES ACTUALITES

==========================================

def format_news(news):
title = news.get("title") or "Sans titre"
description = news.get("description") or ""
snippet = news.get("snippet") or ""

published = news.get("published_at")
source = news.get("source") or "Source inconnue"

news_id = news.get("uuid") or "ID indisponible"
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

if entity_lines:
    entity_text = "\n".join(entity_lines)
else:
    entity_text = "Aucune entité identifiée."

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

📄 EXTRAIT
{snippet or "Non fourni."}

🌍 SOURCE
{source}

🕒 PUBLICATION
{format_date(published)}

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
{news_id}

🔗 ARTICLE
{article_url}

━━━━━━━━━━━━━━━━━━
Source : Marketaux
Aucun signal BUY/SELL généré.
""".strip()

return message

#
==========================================

10. PROGRAMME PRINCIPAL

#
==========================================

def main():
check_config()

print("[BOT] Démarrage Marketaux Telegram")

telegram_send(
    "✅ BOT MARKETAUX DÉMARRÉ\n"
    "Telegram fonctionne.\n"
    "Récupération des actualités en cours."
)

print("[MARKETAUX] Connexion à l'API...")

news_list = get_news()

print(
    f"[MARKETAUX] {len(news_list)} actualité(s) reçue(s)."
)

seen_ids = set()
sent_count = 0

for news in news_list:
    news_id = news.get("uuid")

    if not news_id:
        continue

    if news_id in seen_ids:
        continue

    message = format_news(news)

    telegram_long_message(message)

    seen_ids.add(news_id)
    sent_count += 1

    print("[NEWS] Actualité traitée :", news_id)

print(
    f"[BOT] Terminé. {sent_count} actualité(s) traitée(s)."
)

#
==========================================

11. DEMARRAGE

#
==========================================

if name == "main":
main()