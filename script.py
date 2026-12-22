import json
import websocket

URL = "wss://ws.derivws.com/websockets/v3?app_id=1089"

def main():

    print("Connexion Deriv V3...")

    ws = websocket.create_connection(
        URL,
        timeout=60
    )

    print("CONNEXION REUSSIE")

    # Recherche des symboles
    ws.send(json.dumps({
        "active_symbols": "brief",
        "product_type": "basic",
        "req_id": 1
    }))

    while True:
        msg = json.loads(ws.recv())

        if msg.get("error"):
            raise Exception(msg["error"])

        if msg.get("req_id") == 1:
            break

    symbols = msg.get("active_symbols", [])

    print("Nombre de symboles :", len(symbols))

    boom = next(
        (
            s for s in symbols
            if "BOOM1000" in (
                str(s.get("symbol", "")) +
                str(s.get("display_name", ""))
            ).upper().replace(" ", "")
        ),
        None
    )

    if not boom:
        print("BOOM1000 INTROUVABLE")

        for s in symbols:
            if "BOOM" in str(s.get("display_name", "")).upper():
                print(s)

        return

    symbol = boom["symbol"]

    print("BOOM1000 TROUVE :", symbol)

    # Historique M1
    ws.send(json.dumps({
        "ticks_history": symbol,
        "end": "latest",
        "count": 10,
        "style": "candles",
        "granularity": 60,
        "req_id": 2
    }))

    while True:
        msg = json.loads(ws.recv())

        if msg.get("error"):
            raise Exception(msg["error"])

        if msg.get("req_id") == 2:
            break

    candles = msg.get("candles", [])

    print("BOUGIES M1 :", len(candles))

    for candle in candles:
        print(candle)

    print("TEST TERMINE")

    ws.close()


if __name__ == "__main__":
    main()