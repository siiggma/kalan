"""GLM-OCR dans llama.cpp, sur ce poste. Aucune image ne sort de la machine.

`llama-server` tourne dans un processus à part : s'il manque de mémoire, Kalan continue.
"""

import base64
import json
import math
import secrets
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from types import TracebackType
from typing import Any

import cv2

from kalan.manuscrit import Ecrit, LectureIndisponible
from kalan.ocr import Image

_CONSIGNE = "Text Recognition:"
_JETONS = 128
"""Un champ court. Un modèle qui dépasse tourne en rond."""
_COTE_MINIMUM = 56


class GlmOcr:
    """À ouvrir avec `with` : le modèle occupe la mémoire seulement pendant ce temps."""

    nom = "glm-ocr"

    def __init__(
        self,
        programme: Path,
        modele: Path,
        vision: Path,
        fils: int = 0,
        gpu: bool = False,
        demarrage: float = 180,
        delai: float = 300,
    ) -> None:
        self._commande = [str(programme), "-m", str(modele), "--mmproj", str(vision)]
        self._commande += ["-c", "4096", "-np", "1", "--host", "127.0.0.1"]
        self._commande += ["-ngl", "99" if gpu else "0", "--flash-attn", "off"]
        if fils:
            self._commande += ["-t", str(fils)]
        self._fichiers = (programme, modele, vision)
        self._demarrage, self._delai = demarrage, delai
        self._processus: subprocess.Popen[bytes] | None = None
        self._adresse = ""
        # Le proxy de la machine ne doit jamais recevoir une image.
        self._ouvreur = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._cle = secrets.token_urlsafe(24)

    def __enter__(self) -> "GlmOcr":
        absents = [f.name for f in self._fichiers if not f.is_file()]
        if absents:
            raise LectureIndisponible(f"Fichier absent : {', '.join(absents)}")
        with socket.socket() as prise:
            prise.bind(("127.0.0.1", 0))
            port = prise.getsockname()[1]
        self._adresse = f"http://127.0.0.1:{port}"
        # La clé passe par un fichier : la liste des processus est visible de tous.
        with tempfile.TemporaryDirectory(prefix="kalan-") as dossier:
            cle = Path(dossier) / "cle"
            cle.touch(mode=0o600)
            cle.write_text(self._cle, encoding="ascii")
            commande = [*self._commande, "--port", str(port), "--api-key-file", str(cle)]
            # Ses messages peuvent contenir le texte lu : ils ne sont pas gardés.
            self._processus = subprocess.Popen(
                commande, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
            )
            try:
                self._attendre()
            except BaseException:
                self.fermer()
                raise
        return self

    def __exit__(
        self,
        genre: type[BaseException] | None,
        erreur: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        self.fermer()

    def fermer(self) -> None:
        if self._processus:
            self._processus.kill()
            self._processus.wait()
            self._processus = None

    def _attendre(self) -> None:
        fin = time.monotonic() + self._demarrage
        while time.monotonic() < fin:
            if self._processus is None or self._processus.poll() is not None:
                raise LectureIndisponible("Le modèle du manuscrit s'est arrêté au démarrage")
            try:
                self._demander("/health", None, 2)
                return
            except LectureIndisponible:
                time.sleep(0.2)
        raise LectureIndisponible("Le modèle du manuscrit met trop de temps à démarrer")

    def lire(self, image: Image) -> Ecrit:
        hauteur, largeur = image.shape[:2]
        echelle = max(1.0, _COTE_MINIMUM / min(hauteur, largeur))
        if echelle > 1:
            image = cv2.resize(image, None, fx=echelle, fy=echelle, interpolation=cv2.INTER_CUBIC)  # type: ignore[assignment]
        png = base64.b64encode(cv2.imencode(".png", image)[1].tobytes()).decode("ascii")
        contenu = [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png}"}},
            {"type": "text", "text": _CONSIGNE},
        ]
        corps = {
            "messages": [{"role": "user", "content": contenu}],
            "temperature": 0,
            "max_tokens": _JETONS,
            "logprobs": True,
        }
        reponse = self._demander("/v1/chat/completions", corps, self._delai)
        try:
            choix = reponse["choices"][0]
            texte = str(choix["message"]["content"] or "")
            sondes = [float(j["logprob"]) for j in (choix.get("logprobs") or {})["content"]]
        except (KeyError, IndexError, TypeError, ValueError):
            raise LectureIndisponible("Le modèle du manuscrit a mal répondu") from None
        # Le signe le moins sûr décide : un seul chiffre faux rend la valeur fausse.
        score = min(1.0, math.exp(min(sondes))) if sondes else 0.0
        return Ecrit(texte, score, complet=choix.get("finish_reason") == "stop")

    def _demander(self, route: str, corps: dict[str, Any] | None, delai: float) -> Any:
        demande = urllib.request.Request(
            self._adresse + route,
            data=None if corps is None else json.dumps(corps).encode(),
            headers={"Content-Type": "application/json", "Authorization": f"Bearer {self._cle}"},
        )
        try:
            with self._ouvreur.open(demande, timeout=delai) as reponse:
                return json.load(reponse)
        except (OSError, urllib.error.URLError, ValueError) as erreur:
            nom = type(erreur).__name__
            raise LectureIndisponible(f"Le modèle du manuscrit ne répond pas ({nom})") from None
