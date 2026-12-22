import json
import websocket

URL = "wss://api.derivws.com/trading/v1/options/ws/public"

def main():
    print("1. Connexion à Deriv...")

    ws = websocket.create_connection(URL, timeout=30)

    print("CONNEXION REUSSIE !")

    # Recherche des symboles
    ws.send(json.dumps({
        "active_symbols": "brief",
        "req_id": 1
    }))

    while True:
        response = json.loads(ws.recv())

        if response.get("error"):
            raise Exception(response["error"])

        if response.get("msg_type") == "active_symbols":
            break

    symbols = response.get("active_symbols", [])

    boom = [
        s for s in symbols
        if "BOOM1000" in (
            str(s.get("symbol", "")) +
            str(s.get("display_name", ""))
        ).upper().replace(" ", "")
    ]

    if not boom:
        print("BOOM1000 INTROUVABLE")
        ws.close()
        return

    symbol = boom[0]["symbol"]

    print("SYMBOL TROUVE :", symbol)

    # Récupération des 10 dernières bougies M1
    ws.send(json.dumps({
        "ticks_history": symbol,
        "end": "latest",
        "count": 10,
        "style": "candles",
        "granularity": 60,
        "req_id": 2
    }))

    while True:
        response = json.loads(ws.recv())

        if response.get("error"):
            raise Exception(response["error"])

        if response.get("msg_type") == "history":
            break

    candles = response.get("candles", [])

    print("BOUGIES RECUES :", len(candles))

    for candle in candles:
        print(candle)

    print("\nTEST TERMINE AVEC SUCCES !")

    ws.close()


if __name__ == "__main__":
    main()