import json
import websocket

URL = "wss://api.derivws.com/trading/v1/options/ws/public"


def receive(ws, req_id):
    while True:
        data = json.loads(ws.recv())

        if data.get("error"):
            raise Exception(data["error"])

        if data.get("req_id") == req_id:
            return data


def main():
    ws = None

    try:
        print("CONNEXION A DERIV...")

        ws = websocket.create_connection(
            URL,
            timeout=30
        )

        print("CONNEXION REUSSIE !")

        # 1. Rechercher les symboles
        print("\nRECHERCHE DES MARCHES...")

        ws.send(json.dumps({
            "active_symbols": "brief",
            "req_id": 1
        }))

        response = receive(ws, 1)

        symbols = response.get("active_symbols", [])

        print("Nombre de marchés :", len(symbols))

        boom = None

        for item in symbols:
            name = str(item.get("underlying_symbol_name", ""))
            symbol = str(item.get("underlying_symbol", ""))

            if "BOOM1000" in (name + symbol).upper():
                boom = item
                break

        if not boom:
            print("BOOM1000 INTROUVABLE")

            for item in symbols:
                if "BOOM" in json.dumps(item).upper():
                    print(item)

            return

        symbol = boom["underlying_symbol"]

        print("\nBOOM1000 TROUVE !")
        print("Symbole :", symbol)

        # 2. Télécharger les bougies M1
        print("\nRECUPERATION DES BOUGIES M1...")

        ws.send(json.dumps({
            "ticks_history": symbol,
            "end": "latest",
            "count": 20,
            "style": "candles",
            "granularity": 60,
            "req_id": 2
        }))

        response = receive(ws, 2)

        candles = response.get("candles", [])

        print("\nNOMBRE DE BOUGIES :", len(candles))

        for i, c in enumerate(candles, 1):
            print(f"\nBOUGIE {i}")
            print("TIME :", c.get("epoch"))
            print("OPEN :", c.get("open"))
            print("HIGH :", c.get("high"))
            print("LOW :", c.get("low"))
            print("CLOSE :", c.get("close"))

        print("\nTEST TERMINE AVEC SUCCES !")

    except Exception as e:
        print("\nERREUR :", repr(e))

    finally:
        if ws:
            ws.close()


if __name__ == "__main__":
    main()