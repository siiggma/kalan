"""Tout ce que le service écrit sur le disque est chiffré : fichiers, résultats et corrections.

Un fichier est découpé en blocs, chiffrés un par un : un gros document ne remplit pas la mémoire.
Le numéro du bloc et la marque du dernier font partie du chiffrement, comme le nom du fichier. Un
fichier coupé, mélangé ou échangé avec un autre est donc refusé.
"""

import base64
import os
import shutil
import uuid
from collections.abc import Iterable, Iterator
from pathlib import Path

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.hashes import SHA256
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

_SIGNATURE = b"KALAN\x01"
_SEL = 16
_BLOC = 1024**2
_MARQUE = 16


class Illisible(Exception):
    """Fichier absent, abîmé, ou chiffré avec une autre clé."""


class Coffre:
    def __init__(self, dossier: Path) -> None:
        self._dossier = dossier / "traitements"
        self._dossier.mkdir(parents=True, exist_ok=True, mode=0o700)
        self._cle = _lire_ou_creer(dossier / "cle.bin")

    def ecrire(self, id_: str, nom: str, contenu: bytes) -> None:
        ecriture = self.ouvrir(id_, nom)
        try:
            ecriture.ajouter(contenu)
            ecriture.terminer()
        finally:
            ecriture.abandonner()

    def ouvrir(self, id_: str, nom: str) -> "Ecriture":
        chemin = self._chemin(id_, nom)
        chemin.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        sel = os.urandom(_SEL)
        return Ecriture(chemin, sel, self._pour(sel), _usage(id_, nom))

    def lire(self, id_: str, nom: str) -> bytes:
        return b"".join(self.blocs(id_, nom))

    def blocs(self, id_: str, nom: str) -> Iterator[bytes]:
        usage = _usage(id_, nom)
        try:
            with self._chemin(id_, nom).open("rb") as fichier:
                entete = fichier.read(len(_SIGNATURE) + _SEL)
                if not entete.startswith(_SIGNATURE):
                    raise InvalidTag
                chiffreur = self._pour(entete[len(_SIGNATURE) :])
                numero, bloc = 0, fichier.read(_BLOC + _MARQUE)
                while True:
                    suivant = fichier.read(_BLOC + _MARQUE)
                    yield chiffreur.decrypt(_nonce(numero, not suivant), bloc, usage)
                    if not suivant:
                        return
                    numero, bloc = numero + 1, suivant
        except (OSError, InvalidTag) as erreur:
            raise Illisible(type(erreur).__name__) from None

    def existe(self, id_: str, nom: str) -> bool:
        return self._chemin(id_, nom).is_file()

    def retirer(self, id_: str, nom: str) -> None:
        self._chemin(id_, nom).unlink(missing_ok=True)

    def effacer(self, id_: str) -> None:
        shutil.rmtree(self._dossier / id_, ignore_errors=True)

    def garder_seulement(self, ids: Iterable[str]) -> None:
        """Retire les fichiers laissés par un arrêt brutal pendant un effacement."""
        connus = set(ids)
        for dossier in self._dossier.iterdir():
            if dossier.name not in connus:
                shutil.rmtree(dossier, ignore_errors=True)

    def sceller(self, clair: bytes, usage: str) -> bytes:
        """Pour une petite donnée rangée dans la base."""
        sel = os.urandom(_SEL)
        return sel + self._pour(sel).encrypt(_nonce(0, True), clair, usage.encode())

    def desceller(self, chiffre: bytes, usage: str) -> bytes:
        try:
            sel, reste = chiffre[:_SEL], chiffre[_SEL:]
            return self._pour(sel).decrypt(_nonce(0, True), reste, usage.encode())
        except InvalidTag:
            raise Illisible("InvalidTag") from None

    def _chemin(self, id_: str, nom: str) -> Path:
        return self._dossier / id_ / f"{nom}.bin"

    def _pour(self, sel: bytes) -> AESGCM:
        """Une clé par écriture, tirée de celle du serveur : un nonce ne sert jamais deux fois."""
        info = b"kalan/coffre"
        return AESGCM(HKDF(algorithm=SHA256(), length=32, salt=sel, info=info).derive(self._cle))


class Ecriture:
    """Écrit sous un nom temporaire. Le fichier n'a son vrai nom qu'une fois complet."""

    def __init__(self, chemin: Path, sel: bytes, chiffreur: AESGCM, usage: bytes) -> None:
        self._chemin, self._chiffreur, self._usage = chemin, chiffreur, usage
        self._provisoire = chemin.with_suffix(f".{uuid.uuid4().hex[:8]}.partiel")
        self._fichier = self._provisoire.open("xb")
        self._fichier.write(_SIGNATURE + sel)
        self._reste = bytearray()
        self._numero = 0

    def ajouter(self, donnees: bytes) -> None:
        self._reste += donnees
        # Le dernier bloc porte une marque : il attend donc la fin.
        while len(self._reste) > _BLOC:
            self._bloc(bytes(self._reste[:_BLOC]), False)
            del self._reste[:_BLOC]

    def terminer(self) -> None:
        self._bloc(bytes(self._reste), True)
        self._fichier.flush()
        os.fsync(self._fichier.fileno())
        self._fichier.close()
        self._provisoire.replace(self._chemin)

    def abandonner(self) -> None:
        """Sans effet après `terminer`."""
        self._fichier.close()
        self._provisoire.unlink(missing_ok=True)

    def _bloc(self, clair: bytes, dernier: bool) -> None:
        nonce = _nonce(self._numero, dernier)
        self._fichier.write(self._chiffreur.encrypt(nonce, clair, self._usage))
        self._numero += 1


def ecrire_prive(chemin: Path, contenu: bytes) -> None:
    """Nouveau fichier, lisible par ce seul compte. Sous Windows, le dossier porte les droits."""
    descripteur = os.open(
        chemin, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600
    )
    with os.fdopen(descripteur, "wb") as fichier:
        fichier.write(contenu)
        fichier.flush()
        os.fsync(fichier.fileno())


def _lire_ou_creer(chemin: Path) -> bytes:
    if not chemin.exists():
        ecrire_prive(chemin, base64.b64encode(os.urandom(32)))
    cle = base64.b64decode(chemin.read_bytes())
    if len(cle) != 32:
        raise Illisible("La clé du service est abîmée")
    return cle


def _usage(id_: str, nom: str) -> bytes:
    return f"{id_}/{nom}".encode()


def _nonce(numero: int, dernier: bool) -> bytes:
    return numero.to_bytes(11, "big") + bytes([dernier])
