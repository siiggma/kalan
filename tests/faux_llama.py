"""Remplace llama-server dans les tests : mêmes routes, réponse écrite d'avance."""

import argparse
import json
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path


class Reponse(BaseHTTPRequestHandler):
    def do_GET(self) -> None:
        self._rendre({"status": "ok"})

    def do_POST(self) -> None:
        demande = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if self.headers["Authorization"] != f"Bearer {CLE}":
            self.send_error(401)
            return
        contenu = demande["messages"][0]["content"]
        if len(contenu) == 1:
            # Le second lecteur : la réponse d'avance, et ce qu'il a reçu.
            recu = {"texte": contenu[0]["text"], **demande["chat_template_kwargs"]}
            Path(f"{choix.modele}.recu").write_text(json.dumps(recu), encoding="utf-8")
            texte = Path(choix.modele).read_text(encoding="utf-8")
            self._rendre({"choices": [{"message": {"content": texte}}]})
            return
        image, consigne = contenu
        assert image["image_url"]["url"].startswith("data:image/png;base64,")
        assert consigne["text"] == "Text Recognition:"
        texte = Path(choix.modele).read_text(encoding="utf-8")
        jetons = [{"token": "x", "logprob": v} for v in (-0.01, -0.5)]
        fin = "length" if texte.startswith("sans fin") else "stop"
        contenu = {"message": {"content": texte}, "logprobs": {"content": jetons}}
        self._rendre({"choices": [contenu | {"finish_reason": fin}]})

    def _rendre(self, corps: object) -> None:
        octets = json.dumps(corps).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(octets)))
        self.end_headers()
        self.wfile.write(octets)

    def log_message(self, *_: object) -> None: ...


analyseur = argparse.ArgumentParser()
analyseur.add_argument("-m", dest="modele")
analyseur.add_argument("--port", type=int)
analyseur.add_argument("--api-key-file", type=Path)
choix, _ = analyseur.parse_known_args()
CLE = choix.api_key_file.read_text(encoding="ascii")
if Path(choix.modele).read_text(encoding="utf-8") != "panne":
    HTTPServer(("127.0.0.1", choix.port), Reponse).serve_forever()
