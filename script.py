import json
import websocket

URL = "wss://api.derivws.com/trading/v1/options/ws/public"


def main():
    print("Connexion Deriv...")

    ws = websocket.create_connection(URL, timeout=30)

    print("CONNEXION REUSSIE !")

    ws.send(json.dumps({
        "active_symbols": "full",
        "req_id": 1
    }))

    while True:
        response = json.loads(ws.recv())

        if response.get("error"):
            raise Exception(response["error"])

        if response.get("msg_type") == "active_symbols":
            break

    symbols = response.get("active_symbols", [])

    print("Nombre de symboles :", len(symbols))

    print("\nRECHERCHE BOOM :")

    for item in symbols:
        name = str(
            item.get("underlying_symbol_name", "")
        )
        symbol = str(
            item.get("underlying_symbol", "")
        )

        if "BOOM" in (name + symbol).upper():
            print(name, "|", symbol)

    boom = next(
        (
            item for item in symbols
            if "BOOM1000" in (
                str(item.get("underlying_symbol", "")) +
                str(item.get("underlying_symbol_name", ""))
            ).upper().replace(" ", "")
        ),
        None
    )

    if not boom:
        print("\nBOOM1000 INTROUVABLE")
        print("Champs disponibles :", list(symbols[0].keys()) if symbols else [])
        ws.close()
        return

    symbol = boom["underlying_symbol"]

    print("\nBOOM1000 TROUVE :", symbol)

    print("\nTEST HISTORIQUE M1...")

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

    print("\nTEST TERMINE !")

    ws.close()


if __name__ == "__main__":
    main()