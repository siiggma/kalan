"""Un modèle GGUF dans llama.cpp, sur ce poste. Aucune donnée ne sort de la machine.

`llama-server` tourne dans un processus à part : s'il manque de mémoire, Kalan continue.
"""

import json
import secrets
import socket
import subprocess
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Sequence
from pathlib import Path
from types import TracebackType
from typing import Any, Self


class LectureIndisponible(Exception):
    """Le modèle ne répond pas. Le document n'est pas en cause : on peut réessayer."""


class Llama:
    """À ouvrir avec `with` : le modèle occupe la mémoire seulement pendant ce temps."""

    montre = "Le modèle"
    """Son nom dans un message d'erreur."""

    def __init__(
        self,
        programme: Path,
        modele: Path,
        fichiers: Sequence[Path] = (),
        options: Sequence[str] = (),
        fils: int = 0,
        gpu: bool = False,
        demarrage: float = 180,
        delai: float = 300,
    ) -> None:
        self._commande = [str(programme), "-m", str(modele), *options]
        self._commande += ["-np", "1", "--host", "127.0.0.1", "-ngl", "99" if gpu else "0"]
        if fils:
            self._commande += ["-t", str(fils)]
        self._fichiers = (programme, modele, *fichiers)
        self._demarrage, self._delai = demarrage, delai
        self._processus: subprocess.Popen[bytes] | None = None
        self._adresse = ""
        # Le proxy de la machine ne doit jamais recevoir un document.
        self._ouvreur = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        self._cle = secrets.token_urlsafe(24)

    def __enter__(self) -> Self:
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
                raise LectureIndisponible(f"{self.montre} s'est arrêté au démarrage")
            try:
                self._demander("/health", None, 2)
                return
            except LectureIndisponible:
                time.sleep(0.2)
        raise LectureIndisponible(f"{self.montre} met trop de temps à démarrer")

    def _choix(self, corps: dict[str, Any]) -> tuple[str, dict[str, Any]]:
        """Le texte de la réponse, et tout ce qui l'accompagne."""
        reponse = self._demander("/v1/chat/completions", corps, self._delai)
        try:
            choix: dict[str, Any] = reponse["choices"][0]
            return str(choix["message"]["content"] or ""), choix
        except (KeyError, IndexError, TypeError):
            raise LectureIndisponible(f"{self.montre} a mal répondu") from None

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
            raise LectureIndisponible(f"{self.montre} ne répond pas ({nom})") from None
