import http.server as h
import json
import re
from pathlib import Path
store = Path("/data/orders")
store.touch()
class Orders(h.BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path != "/orders":
            return self.send_error(404)
        amounts = list(map(int, store.read_text().splitlines()))
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps(dict(count=len(amounts), cents=sum(amounts))).encode())
    def do_POST(self):
        if not re.fullmatch("/orders/[1-9][0-9]{0,4}", self.path):
            return self.send_error(400)
        with store.open("a") as out:
            print(self.path[8:], file=out)
        self.send_response(201)
        self.end_headers()
h.HTTPServer(("", 8080), Orders).serve_forever()
