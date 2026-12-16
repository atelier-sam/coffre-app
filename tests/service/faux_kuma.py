"""Un Uptime Kuma de banc : la route de poussée `/api/push/<jeton>` telle que la sert la 1.23
(image louislam/uptime-kuma:1 sur le serveur, mesurée le 2026-09-28) — 200 {"ok":true} pour un
jeton connu, 404 {"ok":false,"msg":"Monitor not found or not active."} sinon.

Chaque requête est gardée (méthode, jeton, paramètres DÉCODÉS) : le banc lit ce que Kuma a
réellement reçu. `bavard=True` fait renvoyer le chemin reçu dans le corps de la réponse — un
Kuma (ou un mandataire) qui répète l'URL, pour éprouver le masquage du jeton par sa valeur.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit


class FauxKuma:
    def __init__(self, jetons, bavard=False):
        self.jetons = set(jetons)
        self.bavard = bavard
        self.requetes = []
        kuma = self

        class Gestion(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def do_GET(self):
                parties = urlsplit(self.path)
                params = {k: v[0] for k, v in parse_qs(parties.query, keep_blank_values=True).items()}
                jeton = parties.path[len("/api/push/"):] if parties.path.startswith("/api/push/") else None
                kuma.requetes.append({"methode": "GET", "jeton": jeton, "params": params})
                if jeton in kuma.jetons:
                    code, corps = 200, {"ok": True}
                else:
                    code, corps = 404, {"ok": False, "msg": "Monitor not found or not active."}
                if kuma.bavard:
                    corps["recu"] = self.path
                octets = json.dumps(corps, separators=(",", ":")).encode()
                self.send_response(code)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(octets)))
                self.end_headers()
                self.wfile.write(octets)

            do_POST = do_GET

        self.serveur = ThreadingHTTPServer(("127.0.0.1", 0), Gestion)
        self.fil = threading.Thread(target=self.serveur.serve_forever, daemon=True)

    @property
    def origine(self):
        return "http://127.0.0.1:%d" % self.serveur.server_address[1]

    def __enter__(self):
        self.fil.start()
        return self

    def __exit__(self, *a):
        self.serveur.shutdown()
        self.serveur.server_close()
