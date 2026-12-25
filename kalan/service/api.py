"""API du service. Elle range et répond : elle ne lit jamais un document elle-même."""

import asyncio
import base64
import hashlib
import json
import logging
import re
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Annotated, Any

from fastapi import Depends, FastAPI, Header, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException

from kalan import __version__
from kalan.contrat import (
    VERSION_API,
    Capacites,
    Code,
    Correction,
    Demande,
    ErreurService,
    Etat,
    EtatService,
    Lot,
    Machine,
    Modele,
    Probleme,
    Profil,
    Resultat,
    Traitement,
    en_json,
)
from kalan.lecture.formats import Format
from kalan.modeles import VERSION_FORMAT
from kalan.moteur import LANGUES
from kalan.profils import detection
from kalan.service import modeles
from kalan.service.coffre import Coffre, Illisible
from kalan.service.equipe import FICHIER, RESULTAT, Equipe, Reglages
from kalan.service.suivi import Compte, Durees, Fiche, Suivi

_technique = logging.getLogger(__name__)
_CORPS_MAX = 32 * 1024**2
"""Une correction contient les mots de toutes ses pages."""
_ATTENDRE_MAX = 60
_PAS = 0.2
_CORRELATION = re.compile(r"[\w.-]{1,64}")
_DIGEST = re.compile(r"sha-256=:([A-Za-z0-9+/=]{44}):")
_PLAGE = re.compile(r"(\d{1,4})(?:-(\d{1,4}))?")


@dataclass(frozen=True)
class Service:
    dossier: Path
    reglages: Reglages
    machine: Machine
    durees: Durees = field(default_factory=Durees)
    attente_max: int = 1000
    """Traitements en attente, par application."""


@dataclass(frozen=True)
class _Outils:
    service: Service
    suivi: Suivi
    coffre: Coffre
    equipe: Equipe


def creer(service: Service) -> FastAPI:
    @asynccontextmanager
    async def vie(app: FastAPI) -> AsyncIterator[None]:
        coffre = Coffre(service.dossier)
        suivi = Suivi(service.dossier, service.durees)
        equipe = Equipe(service.dossier, suivi, coffre, service.reglages)
        await run_in_threadpool(equipe.demarrer)
        app.state.outils = _Outils(service, suivi, coffre, equipe)
        yield
        await run_in_threadpool(equipe.arreter)
        suivi.fermer()

    # La page de documentation de FastAPI charge des fichiers venus d'Internet.
    app = FastAPI(
        title="Kalan Engine",
        version=VERSION_API,
        lifespan=vie,
        docs_url=None,
        redoc_url=None,
        openapi_url=None,
        responses={"default": {"model": Probleme}},
    )
    app.middleware("http")(_encadrer)
    app.add_exception_handler(ErreurService, _refuser)
    app.add_exception_handler(RequestValidationError, _mal_ecrite)
    app.add_exception_handler(HTTPException, _absente)
    _routes(app)
    return app


async def _encadrer(
    demande: Request, suivante: Callable[[Request], Awaitable[Response]]
) -> Response:
    recue = demande.headers.get("x-correlation-id", "")
    correlation = recue if _CORRELATION.fullmatch(recue) else None
    demande.state.correlation = correlation
    try:
        if not demande.url.path.endswith("/fichier"):
            _limiter_le_corps(demande)
        reponse = await suivante(demande)
    except ErreurService as erreur:
        reponse = _reponse(erreur.probleme(correlation))
    except Exception as erreur:
        # Le message peut contenir une donnée du document : seul son genre est noté.
        _technique.error("%s : %s", correlation, type(erreur).__name__)
        interne = ErreurService(Code.ERREUR_INTERNE, "Le service a rencontré une erreur")
        reponse = _reponse(interne.probleme(correlation))
    reponse.headers["Cache-Control"] = "no-store"
    if correlation:
        reponse.headers["X-Correlation-Id"] = correlation
    return reponse


def _limiter_le_corps(demande: Request) -> None:
    taille = demande.headers.get("content-length")
    if "transfer-encoding" in demande.headers or (taille and int(taille) > _CORPS_MAX):
        raise ErreurService(Code.DEMANDE_INVALIDE, "Demande trop grande ou de taille inconnue")


def _reponse(probleme: Probleme) -> JSONResponse:
    entetes = {"Retry-After": "10"} if probleme.status in (429, 503) else {}
    if probleme.status == 401:
        entetes["WWW-Authenticate"] = "Bearer"
    return JSONResponse(
        en_json(probleme), probleme.status, entetes, media_type="application/problem+json"
    )


async def _refuser(demande: Request, erreur: Exception) -> Response:
    assert isinstance(erreur, ErreurService)
    return _reponse(erreur.probleme(demande.state.correlation))


async def _mal_ecrite(demande: Request, erreur: Exception) -> Response:
    assert isinstance(erreur, RequestValidationError)
    # Seulement l'endroit : la valeur reçue peut venir d'un document.
    lieux = [".".join(str(x) for x in e["loc"][1:]) for e in erreur.errors()[:5]]
    titre = "Demande mal écrite : " + (", ".join(x for x in lieux if x) or "corps")
    return _reponse(
        ErreurService(Code.DEMANDE_INVALIDE, titre[:300]).probleme(demande.state.correlation)
    )


async def _absente(demande: Request, _: Exception) -> Response:
    return _reponse(
        ErreurService(Code.INCONNU, "Adresse inconnue").probleme(demande.state.correlation)
    )


def _outils(demande: Request) -> _Outils:
    outils: _Outils = demande.app.state.outils
    return outils


_PORTEUR = HTTPBearer(auto_error=False, description="Clé créée par « kalan cle creer »")


def _application(
    demande: Request, porteur: Annotated[HTTPAuthorizationCredentials | None, Depends(_PORTEUR)]
) -> int:
    connue = _outils(demande).suivi.reconnaitre(porteur.credentials) if porteur else None
    if connue is None:
        raise ErreurService(Code.CLE_REFUSEE, "Clé absente ou inconnue")
    return connue


_App = Annotated[int, Depends(_application)]
_Ici = Annotated[_Outils, Depends(_outils)]


def _routes(app: FastAPI) -> None:
    app.get("/v1/sante")(sante)
    app.get("/v1/etat")(etat)
    app.get("/v1/capacites")(capacites)
    app.get("/v1/modeles")(lister_modeles)
    app.post("/v1/traitements", status_code=201)(declarer)
    app.get("/v1/traitements/{id}")(suivre)
    app.put(
        "/v1/traitements/{id}/fichier",
        openapi_extra={
            "requestBody": {
                "required": True,
                "content": {
                    "application/octet-stream": {"schema": {"type": "string", "format": "binary"}}
                },
            }
        },
    )(envoyer)
    app.get("/v1/traitements/{id}/resultat", response_model=Resultat)(resultat)
    app.get(
        "/v1/traitements/{id}/pages/{numero}/image",
        response_class=Response,
        responses={200: {"content": {"image/jpeg": {}}}},
    )(image)
    app.post("/v1/traitements/{id}/annulation")(annuler)
    app.delete("/v1/traitements/{id}", status_code=204)(effacer)
    app.get("/v1/lots/{lot}")(lire_lot)
    app.post("/v1/lots/{lot}/annulation")(annuler_lot)
    app.get("/v1/profils/{code}")(lire_profil)
    app.put("/v1/profils/{code}", status_code=204)(ranger_profil)
    app.delete("/v1/profils/{code}", status_code=204)(retirer_profil)
    app.put("/v1/corrections/{id}", status_code=204)(ranger_correction)
    app.delete("/v1/corrections/{id}", status_code=204)(retirer_correction)


def sante() -> dict[str, str]:
    return {"etat": "ok"}


def etat(ici: _Ici, application: _App) -> EtatService:
    compte: Compte = ici.suivi.compter()
    ancien = compte.plus_ancien
    return EtatService(
        version_kalan=__version__,
        en_attente=compte.en_attente,
        en_cours=compte.en_cours,
        termines=compte.termines,
        echecs=compte.echecs,
        plus_ancien_secondes=None if ancien is None else round(ancien),
        lecteurs_actifs=ici.equipe.prets(),
        memoire_mo=round(ici.equipe.memoire() / 1024**2),
        machine=ici.service.machine,
        durees_ms=ici.equipe.durees(),
    )


def capacites(ici: _Ici, application: _App) -> Capacites:
    outils = ici.service.reglages.outils
    return Capacites(
        version_kalan=__version__,
        version_format=VERSION_FORMAT,
        formats=[f.value for f in Format],
        langues=list(LANGUES),
        moteurs=list(detection.moteurs()),
        manuscrit=outils.manuscrit is not None,
        second_lecteur=outils.second is not None,
        sans_libelle=outils.gliner is not None,
        limites={
            "taille": outils.limites.taille,
            "pages": outils.limites.pages,
            "en_attente": ici.service.attente_max,
            "duree_secondes": round(ici.service.reglages.duree_max),
        },
    )


def lister_modeles(ici: _Ici, application: _App) -> list[Modele]:
    return modeles.lister(ici.service.dossier)


def declarer(
    demande: Demande, requete: Request, reponse: Response, ici: _Ici, application: _App
) -> Traitement:
    limites = ici.service.reglages.outils.limites
    if demande.taille and demande.taille > limites.taille:
        raise ErreurService(Code.FICHIER_TROP_GRAND, "Fichier trop grand")
    options = demande.options
    if options.second_lecteur != "jamais" and not ici.service.reglages.outils.second:
        raise ErreurService(Code.DEMANDE_INVALIDE, "Ce serveur n'a pas de second lecteur")
    if options.modele and not modeles.existe(ici.service.dossier, options.modele):
        raise ErreurService(Code.MODELE_INCONNU, "Ce modèle n'est pas sur le serveur")
    complete = demande
    if demande.profil:
        profil = _lire_profil(ici, application, demande.profil)
        if options.type_impose and options.type_impose not in {t.code for t in profil.types}:
            raise ErreurService(Code.DEMANDE_INVALIDE, "Le type imposé n'est pas dans le profil")
        complete = demande.model_copy(update={"types": profil.types, "profil": None})
    fiche, nouveau = ici.suivi.creer(
        application,
        demande.cle,
        demande.model_dump_json().encode(),
        lambda id_: ici.coffre.sceller(complete.model_dump_json().encode(), f"demande/{id_}"),
        demande.lot,
        demande.priorite,
        requete.state.correlation,
        ici.service.attente_max,
    )
    if not nouveau:
        reponse.status_code = 200
    return _traitement(fiche)


async def envoyer(
    id: str,
    requete: Request,
    ici: _Ici,
    application: _App,
    content_digest: Annotated[str | None, Header()] = None,
) -> Traitement:
    fiche = await run_in_threadpool(ici.suivi.trouver, application, id)
    if fiche.etat is not Etat.ATTEND_FICHIER:
        # La réponse du premier envoi s'est perdue : le fichier est déjà là.
        return _traitement(fiche)
    demande = Demande.model_validate_json(ici.coffre.desceller(fiche.demande, f"demande/{id}"))
    limite = ici.service.reglages.outils.limites.taille
    attendu = _attendu(content_digest)
    recu, empreinte = 0, hashlib.sha256()
    ecriture = await run_in_threadpool(ici.coffre.ouvrir, id, FICHIER)
    try:
        async for morceau in requete.stream():
            recu += len(morceau)
            if recu > limite:
                raise ErreurService(Code.FICHIER_TROP_GRAND, "Fichier trop grand")
            empreinte.update(morceau)
            await run_in_threadpool(ecriture.ajouter, morceau)
        if not recu:
            raise ErreurService(Code.FICHIER_INCOMPLET, "Aucun fichier reçu")
        if (demande.taille and recu != demande.taille) or (
            attendu and attendu != empreinte.digest()
        ):
            raise ErreurService(Code.FICHIER_INCOMPLET, "Le fichier reçu n'est pas complet")
        await run_in_threadpool(ecriture.terminer)
    finally:
        await run_in_threadpool(ecriture.abandonner)
    await run_in_threadpool(ici.suivi.fichier_recu, id)
    if not await run_in_threadpool(ici.suivi.a_garder, id):
        # Annulé ou effacé pendant l'envoi.
        await run_in_threadpool(ici.coffre.effacer, id)
    ici.equipe.reveiller()
    return _traitement(await run_in_threadpool(ici.suivi.trouver, application, id))


async def suivre(
    id: str,
    ici: _Ici,
    application: _App,
    attendre: Annotated[int, Query(ge=0, le=_ATTENDRE_MAX)] = 0,
) -> Traitement:
    """`attendre` : répond dès que l'état change, ou après ce nombre de secondes."""
    fin = time.monotonic() + attendre
    depart = await run_in_threadpool(ici.suivi.trouver, application, id)
    fiche = depart
    while (
        not fiche.etat.fini
        and fiche.etat is depart.etat
        and time.monotonic() < fin
        and not ici.equipe.arret.is_set()
    ):
        await asyncio.sleep(_PAS)
        fiche = await run_in_threadpool(ici.suivi.trouver, application, id)
    return _traitement(fiche)


def resultat(
    id: str,
    ici: _Ici,
    application: _App,
    pages: Annotated[str | None, Query(description="Par exemple 1-50")] = None,
) -> Response:
    _termine(ici, application, id)
    lu = _lire(ici, id, RESULTAT)
    if pages is not None:
        plage = _PLAGE.fullmatch(pages)
        if plage is None:
            raise ErreurService(Code.DEMANDE_INVALIDE, "Demande mal écrite : pages")
        debut, fin = int(plage[1]), int(plage[2] or plage[1])
        contenu: dict[str, Any] = json.loads(lu)
        document = contenu["document"]
        document["pages"] = [p for p in document["pages"] if debut <= p["numero"] <= fin]
        lu = json.dumps(contenu, ensure_ascii=False).encode()
    return Response(lu, media_type="application/json")


def image(id: str, numero: int, ici: _Ici, application: _App) -> Response:
    _termine(ici, application, id)
    if not ici.coffre.existe(id, f"page-{numero}"):
        raise ErreurService(Code.INCONNU, "Cette page n'a pas d'image")
    return Response(_lire(ici, id, f"page-{numero}"), media_type="image/jpeg")


def annuler(id: str, ici: _Ici, application: _App) -> Traitement:
    ici.suivi.trouver(application, id)
    if ici.suivi.annuler(id):
        ici.coffre.effacer(id)
    return _traitement(ici.suivi.trouver(application, id))


def effacer(id: str, ici: _Ici, application: _App) -> None:
    ici.suivi.trouver(application, id)
    ici.suivi.effacer(id)
    ici.coffre.effacer(id)


def lire_lot(lot: str, ici: _Ici, application: _App) -> Lot:
    fiches = ici.suivi.du_lot(application, lot)
    if not fiches:
        raise ErreurService(Code.INCONNU, "Lot inconnu")
    return Lot(lot=lot, traitements=[_traitement(f) for f in fiches])


def annuler_lot(lot: str, ici: _Ici, application: _App) -> Lot:
    for traitement in lire_lot(lot, ici, application).traitements:
        if ici.suivi.annuler(traitement.id):
            ici.coffre.effacer(traitement.id)
    return lire_lot(lot, ici, application)


def lire_profil(code: str, ici: _Ici, application: _App) -> Profil:
    return _lire_profil(ici, application, code)


def ranger_profil(code: str, profil: Profil, ici: _Ici, application: _App) -> None:
    if not re.fullmatch(r"[a-z][a-z0-9_]{0,49}", code):
        raise ErreurService(Code.DEMANDE_INVALIDE, "Demande mal écrite : code")
    contenu = ici.coffre.sceller(profil.model_dump_json().encode(), f"profil/{application}/{code}")
    ici.suivi.ranger_profil(application, code, contenu)


def retirer_profil(code: str, ici: _Ici, application: _App) -> None:
    if not ici.suivi.retirer_profil(application, code):
        raise ErreurService(Code.INCONNU, "Profil inconnu")


def ranger_correction(id: str, correction: Correction, ici: _Ici, application: _App) -> None:
    if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", id):
        raise ErreurService(Code.DEMANDE_INVALIDE, "Demande mal écrite : id")
    if correction.jeu == "test":
        # Un document de test sert à noter Kalan : il ne doit jamais l'aider.
        raise ErreurService(Code.DEMANDE_INVALIDE, "Un document de test ne peut pas servir ici")
    contenu = ici.coffre.sceller(
        correction.model_dump_json().encode(), f"correction/{application}/{id}"
    )
    quand = correction.validee_le.timestamp()
    ici.suivi.ranger_correction(application, id, correction.type, quand, contenu)


def retirer_correction(id: str, ici: _Ici, application: _App) -> None:
    if not ici.suivi.retirer_correction(application, id):
        raise ErreurService(Code.INCONNU, "Correction inconnue")


def _termine(ici: _Outils, application: int, id_: str) -> None:
    fiche = ici.suivi.trouver(application, id_)
    if fiche.etat in (Etat.ECHEC, Etat.ANNULE):
        raise ErreurService(Code.INCONNU, "Ce traitement n'a pas de résultat")
    if fiche.etat is not Etat.TERMINE:
        raise ErreurService(Code.PAS_TERMINE, "Le traitement n'est pas terminé")


def _lire(ici: _Outils, id_: str, nom: str) -> bytes:
    try:
        return ici.coffre.lire(id_, nom)
    except Illisible:
        raise ErreurService(Code.EFFACE, "Ce traitement a été effacé") from None


def _lire_profil(ici: _Outils, application: int, code: str) -> Profil:
    contenu = ici.suivi.profil(application, code)
    if contenu is None:
        raise ErreurService(Code.INCONNU, "Profil inconnu")
    return Profil.model_validate_json(ici.coffre.desceller(contenu, f"profil/{application}/{code}"))


def _attendu(entete: str | None) -> bytes | None:
    if entete is None:
        return None
    trouve = _DIGEST.search(entete)
    if trouve is None:
        raise ErreurService(Code.DEMANDE_INVALIDE, "Demande mal écrite : Content-Digest")
    return base64.b64decode(trouve[1])


def _traitement(fiche: Fiche) -> Traitement:
    erreur = (
        ErreurService(fiche.code, fiche.message or "").probleme(fiche.correlation)
        if fiche.code
        else None
    )
    if erreur:
        # Les nouveaux essais sont déjà faits : recommencer demande une nouvelle clé.
        erreur.reessayable = False
    return Traitement(
        id=fiche.id,
        etat=fiche.etat,
        etape=fiche.etape,
        pages_lues=fiche.pages_lues,
        pages=fiche.pages,
        essai=fiche.essai,
        lot=fiche.lot,
        cree_le=datetime.fromtimestamp(fiche.cree_le, UTC),
        expire_le=None if fiche.expire_le is None else datetime.fromtimestamp(fiche.expire_le, UTC),
        erreur=erreur,
    )
