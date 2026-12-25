"""Client Python du service Kalan Engine. Il ne charge aucun modèle.

with KalanEngine.local() as kalan:
    resultat = kalan.lire("facture.pdf", types)
"""

import base64
import hashlib
import http.client
import json
import os
import ssl
import sys
import time
import uuid
from collections.abc import Callable, Iterator, Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any, BinaryIO, Self
from urllib.parse import quote, urlsplit

from pydantic import BaseModel

from kalan.contrat import (
    Capacites,
    Code,
    Correction,
    Demande,
    ErreurService,
    Etat,
    EtatService,
    Lot,
    Modele,
    Options,
    Profil,
    Resultat,
    Traitement,
)
from kalan.types import TypeAttendu

CONNEXION = "KALAN_CONNEXION"
"""Variable qui donne un autre fichier de connexion que celui de la machine."""
_BLOC = 1024**2
_PAUSES = (0.5, 1.0, 2.0, 5.0)


class ServiceInjoignable(ErreurService):
    """Le service est arrêté, ou l'adresse est fausse. On peut réessayer plus tard."""

    def __init__(self) -> None:
        super().__init__("SERVICE_INJOIGNABLE", "Kalan Engine ne répond pas")

    @property
    def reessayable(self) -> bool:
        return True


class KalanEngine:
    def __init__(
        self,
        adresse: str,
        cle: str,
        delai: float = 90,
        autorite: Path | None = None,
        correlation: str | None = None,
        reseau_prive: bool = False,
    ) -> None:
        """`autorite` : certificat de l'entreprise, si celui du service n'est pas public.

        `reseau_prive` : le service est sur la même machine, dans un autre conteneur.
        """
        parties = urlsplit(adresse)
        locale = parties.hostname in ("127.0.0.1", "::1", "localhost")
        if parties.scheme not in ("http", "https") or not parties.hostname:
            raise ValueError("Adresse de Kalan Engine mal écrite")
        if parties.scheme == "http" and not (locale or reseau_prive):
            raise ValueError("Une adresse sur le réseau doit être en HTTPS")
        self._parties, self._cle, self._delai = parties, cle, delai
        self._correlation = correlation
        self._tls = (
            ssl.create_default_context(cafile=str(autorite) if autorite else None)
            if parties.scheme == "https"
            else None
        )
        self._connexion: http.client.HTTPConnection | None = None

    @classmethod
    def local(cls, fichier: Path | None = None, **reglages: Any) -> Self:
        """Trouve le service de cette machine et sa clé dans un fichier protégé."""
        chemin = fichier or fichier_de_connexion()
        try:
            lu = json.loads(chemin.read_text(encoding="utf-8"))
            prive = bool(lu.get("reseau_prive"))
            return cls(lu["adresse"], lu["cle"], reseau_prive=prive, **reglages)
        except (OSError, KeyError, TypeError, AttributeError, json.JSONDecodeError):
            raise ServiceInjoignable from None

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *_: object) -> None:
        self.fermer()

    def fermer(self) -> None:
        if self._connexion:
            self._connexion.close()
            self._connexion = None

    # En une fois

    def lire(
        self,
        fichier: str | Path,
        types: Sequence[TypeAttendu] = (),
        *,
        options: Options | None = None,
        cle: str | None = None,
        attente: float = 900,
        image: Callable[[int, bytes], None] | None = None,
    ) -> Resultat:
        """Envoie, attend, reçoit, puis efface la copie du service."""
        chemin = Path(fichier)
        demande = Demande(
            cle=cle or uuid.uuid4().hex,
            nom=chemin.name,
            taille=chemin.stat().st_size or None,
            types=list(types),
            options=options or Options(images=image is not None),
        )
        traitement = self.declarer(demande)
        try:
            if traitement.etat is Etat.ATTEND_FICHIER:
                self.envoyer(traitement.id, chemin)
            fini = self.attendre(traitement.id, attente)
            if fini.etat is not Etat.TERMINE:
                raise _echec(fini)
            resultat = self.resultat(traitement.id)
            if image:
                for page in resultat.document.pages:
                    with suppress(_Absente):
                        image(page.numero, self.image(traitement.id, page.numero))
        except ServiceInjoignable:
            # Avec la même clé, l'application reprendra ce traitement plus tard.
            raise
        except BaseException:
            with suppress(ErreurService):
                self.effacer(traitement.id)
            raise
        self.effacer(traitement.id)
        return resultat

    def attendre(self, id_: str, secondes: float = 900) -> Traitement:
        """Attend la fin. Après ce délai, le traitement est annulé."""
        fin = time.monotonic() + secondes
        while True:
            reste = max(0, fin - time.monotonic())
            traitement = self.suivre(id_, min(30, int(reste)))
            if traitement.etat.fini:
                return traitement
            if not reste:
                self.annuler(id_)
                raise ErreurService(Code.DUREE_DEPASSEE, "Le document n'est pas lu à temps")
            if reste < 1:
                time.sleep(reste)

    # Une opération de l'API chacune

    def sante(self) -> bool:
        try:
            self._demander("GET", "/v1/sante", essais=1)
        except ErreurService:
            return False
        return True

    def etat(self) -> EtatService:
        return EtatService.model_validate_json(self._demander("GET", "/v1/etat"))

    def capacites(self) -> Capacites:
        return Capacites.model_validate_json(self._demander("GET", "/v1/capacites"))

    def modeles(self) -> list[Modele]:
        lus = json.loads(self._demander("GET", "/v1/modeles"))
        return [Modele.model_validate(m) for m in lus]

    def declarer(self, demande: Demande) -> Traitement:
        return _traitement(self._demander("POST", "/v1/traitements", demande))

    def envoyer(self, id_: str, fichier: Path) -> Traitement:
        with fichier.open("rb") as ouvert:
            somme = hashlib.file_digest(ouvert, "sha256").digest()
        entetes = {
            "Content-Type": "application/octet-stream",
            "Content-Length": str(fichier.stat().st_size),
            "Content-Digest": f"sha-256=:{base64.b64encode(somme).decode()}:",
        }
        route = f"/v1/traitements/{quote(id_, safe='')}/fichier"
        return _traitement(self._demander("PUT", route, fichier, entetes))

    def suivre(self, id_: str, attendre: int = 0) -> Traitement:
        route = f"/v1/traitements/{quote(id_, safe='')}"
        return _traitement(self._demander("GET", f"{route}?attendre={attendre}"))

    def resultat(self, id_: str, pages: str | None = None) -> Resultat:
        route = f"/v1/traitements/{quote(id_, safe='')}/resultat"
        suite = f"?pages={quote(pages)}" if pages else ""
        return Resultat.model_validate_json(self._demander("GET", route + suite))

    def image(self, id_: str, page: int) -> bytes:
        return self._demander("GET", f"/v1/traitements/{quote(id_, safe='')}/pages/{page}/image")

    def annuler(self, id_: str) -> Traitement:
        route = f"/v1/traitements/{quote(id_, safe='')}/annulation"
        return _traitement(self._demander("POST", route))

    def effacer(self, id_: str) -> None:
        """À appeler quand le résultat est bien enregistré : le service n'en garde rien."""
        try:
            self._demander("DELETE", f"/v1/traitements/{quote(id_, safe='')}")
        except ErreurService as erreur:
            if erreur.code != Code.EFFACE:
                raise

    def lot(self, lot: str) -> Lot:
        return Lot.model_validate_json(self._demander("GET", f"/v1/lots/{quote(lot, safe='')}"))

    def annuler_lot(self, lot: str) -> Lot:
        route = f"/v1/lots/{quote(lot, safe='')}/annulation"
        return Lot.model_validate_json(self._demander("POST", route))

    def profil(self, code: str) -> Profil:
        lu = self._demander("GET", f"/v1/profils/{quote(code, safe='')}")
        return Profil.model_validate_json(lu)

    def ranger_profil(self, code: str, types: Sequence[TypeAttendu]) -> None:
        profil = Profil(types=list(types))
        self._demander("PUT", f"/v1/profils/{quote(code, safe='')}", profil)

    def retirer_profil(self, code: str) -> None:
        self._demander("DELETE", f"/v1/profils/{quote(code, safe='')}")

    def corriger(self, id_: str, correction: Correction) -> None:
        self._demander("PUT", f"/v1/corrections/{quote(id_, safe='')}", correction)

    def retirer_correction(self, id_: str) -> None:
        self._demander("DELETE", f"/v1/corrections/{quote(id_, safe='')}")

    # Transport

    def _demander(
        self,
        methode: str,
        route: str,
        corps: BaseModel | Path | None = None,
        entetes: dict[str, str] | None = None,
        essais: int = len(_PAUSES) + 1,
    ) -> bytes:
        """Toutes les opérations peuvent être répétées sans créer de doublon."""
        for essai in range(essais):
            try:
                return self._une_fois(methode, route, corps, entetes or {})
            except ErreurService as erreur:
                attendu = erreur.code == Code.PAS_TERMINE
                if not erreur.reessayable or attendu or essai == essais - 1:
                    raise
            time.sleep(_PAUSES[essai])
        raise AssertionError

    def _une_fois(
        self, methode: str, route: str, corps: BaseModel | Path | None, entetes: dict[str, str]
    ) -> bytes:
        entetes = {"Authorization": f"Bearer {self._cle}", **entetes}
        if self._correlation:
            entetes["X-Correlation-Id"] = self._correlation
        envoi: bytes | Iterator[bytes] | None = None
        ouvert: BinaryIO | None = None
        if isinstance(corps, BaseModel):
            envoi = corps.model_dump_json().encode()
            entetes["Content-Type"] = "application/json"
        elif corps is not None:
            ouvert = corps.open("rb")
            envoi = _blocs(ouvert)
        try:
            if self._connexion is None:
                self._connexion = self._ouvrir()
            self._connexion.request(methode, route, envoi, entetes)
            reponse = self._connexion.getresponse()
            lu = reponse.read()
        except (OSError, http.client.HTTPException):
            self.fermer()
            raise ServiceInjoignable from None
        finally:
            if ouvert:
                ouvert.close()
        if reponse.status >= 400:
            # Un refus peut arriver avant la fin de l'envoi : cette connexion n'est plus sûre.
            self.fermer()
            raise _refus(reponse.status, lu)
        return lu

    def _ouvrir(self) -> http.client.HTTPConnection:
        # http.client ignore le proxy de la machine : un document ne doit pas y passer.
        hote, port = self._parties.hostname or "", self._parties.port
        if self._tls:
            return http.client.HTTPSConnection(hote, port, timeout=self._delai, context=self._tls)
        return http.client.HTTPConnection(hote, port, timeout=self._delai)


class _Absente(ErreurService):
    """Rien à cette adresse."""


def fichier_de_connexion() -> Path:
    if impose := os.environ.get(CONNEXION):
        return Path(impose)
    if sys.platform == "win32":
        return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / "Kalan" / "connexion.json"
    return Path("/etc/kalan/connexion.json")


def _blocs(ouvert: BinaryIO) -> Iterator[bytes]:
    while bloc := ouvert.read(_BLOC):
        yield bloc


def _traitement(lu: bytes) -> Traitement:
    return Traitement.model_validate_json(lu)


def _refus(statut: int, lu: bytes) -> ErreurService:
    try:
        corps = json.loads(lu)
        code, titre = str(corps["code"]), str(corps["title"])
    except (ValueError, KeyError, TypeError):
        return ErreurService(Code.ERREUR_INTERNE, f"Réponse {statut} inattendue")
    genre = _Absente if statut == 404 else ErreurService
    return genre(code, titre, corps.get("correlation"))


def _echec(traitement: Traitement) -> ErreurService:
    if traitement.erreur is None:
        return ErreurService(Code.INCONNU, "Le traitement a été annulé")
    erreur = traitement.erreur
    return ErreurService(erreur.code, erreur.title, erreur.correlation)
