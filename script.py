import socket
import websocket
import json

SERVERS = [
    "ws.derivws.com",
    "ws.binaryws.com",
    "api.derivws.com"
]

URLS = [
    "wss://api.derivws.com/trading/v1/options/ws/public",
    "wss://ws.derivws.com/websockets/v3?app_id=1089",
    "wss://ws.binaryws.com/websockets/v3?app_id=1089"
]

print("================================")
print(" DIAGNOSTIC DERIV")
print("================================")

# TEST 1 : DNS
print("\n[1] TEST DNS")

for server in SERVERS:
    try:
        ip = socket.getaddrinfo(server, 443)
        print(f"OK {server} :", ip[0][4][0])
    except Exception as e:
        print(f"ECHEC DNS {server} :", e)

# TEST 2 : WEBSOCKET
print("\n[2] TEST WEBSOCKET")

for url in URLS:
    print("\nTest :", url)

    ws = None

    try:
        ws = websocket.create_connection(
            url,
            timeout=20
        )

        print("CONNEXION REUSSIE !")

        ws.send(json.dumps({"ping": 1}))

        try:
            print("Réponse :", ws.recv())
        except Exception as e:
            print("Connexion établie, réponse ping :", e)

    except Exception as e:
        print("ECHEC :", repr(e))

    finally:
        if ws:
            ws.close()

print("\n================================")
print(" DIAGNOSTIC TERMINE")
print("================================")