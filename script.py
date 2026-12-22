import json
import websocket
import sys

URL = "wss://ws.binaryws.com/websockets/v3?app_id=1089"


def recevoir_reponse(ws, req_id):
    while True:
        message = json.loads(ws.recv())

        if message.get("error"):
            raise Exception(message["error"])

        if message.get("req_id") == req_id:
            return message


def main():
    ws = None

    try:
        print("================================")
        print(" TEST CONNEXION DERIV BOOM1000")
        print("================================")

        print("\n1. Connexion au serveur...")

        ws = websocket.create_connection(
            URL,
            timeout=30,
            origin="https://app.deriv.com"
        )

        print("CONNEXION REUSSIE !")

        # Recherche des symboles
        print("\n2. Recherche des marchés...")

        ws.send(json.dumps({
            "active_symbols": "brief",
            "req_id": 1
        }))

        response = recevoir_reponse(ws, 1)

        symbols = response.get("active_symbols", [])

        print("Nombre de marchés :", len(symbols))

        boom = None

        for item in symbols:
            name = str(item.get("display_name", "")).upper()
            symbol = str(item.get("symbol", "")).upper()

            if "BOOM1000" in name or "BOOM1000" in symbol:
                boom = item
                break

        if not boom:
            print("\nBOOM1000 INTROUVABLE")

            print("\nMarchés BOOM disponibles :")

            for item in symbols:
                if "BOOM" in str(item.get("display_name", "")).upper():
                    print(item)

            return

        symbol = boom["symbol"]

        print("\nBOOM1000 TROUVE !")
        print("Nom :", boom.get("display_name"))
        print("Symbole :", symbol)

        # Récupération des bougies M1
        print("\n3. Récupération des bougies M1...")

        ws.send(json.dumps({
            "ticks_history": symbol,
            "end": "latest",
            "count": 10,
            "style": "candles",
            "granularity": 60,
            "req_id": 2
        }))

        response = recevoir_reponse(ws, 2)

        candles = response.get("candles", [])

        print("\nBOUGIES RECUES :", len(candles))

        for i, candle in enumerate(candles, 1):
            print(f"\nBOUGIE {i}")
            print("Heure :", candle.get("epoch"))
            print("Open :", candle.get("open"))
            print("High :", candle.get("high"))
            print("Low :", candle.get("low"))
            print("Close :", candle.get("close"))

        print("\n================================")
        print("TEST TERMINE AVEC SUCCES")
        print("================================")

    except websocket.WebSocketBadStatusException as e:
        print("\nERREUR DE CONNEXION WEBSOCKET")
        print(e)

    except Exception as e:
        print("\nERREUR :", str(e))

    finally:
        if ws:
            ws.close()


if __name__ == "__main__":
    main()