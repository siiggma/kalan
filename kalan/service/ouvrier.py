"""Processus qui lit. Il ouvre des fichiers non fiables : il n'a ni la clé du coffre, ni la base.

Il répond par des octets, jamais par des objets Python : un fichier piégé qui prendrait sa place ne
pourrait donc rien faire exécuter au service.
"""

import json
import logging
import signal
import sys
import tempfile
import time
from collections.abc import Callable, Sequence
from contextlib import suppress
from dataclasses import dataclass, field
from multiprocessing import connection
from multiprocessing.synchronize import Event
from pathlib import Path
from typing import TYPE_CHECKING, Any, Protocol

from pydantic import TypeAdapter

from kalan import __version__
from kalan.contrat import Code, Correction, Coupure, Doute, Options, Resultat
from kalan.erreurs import CodeErreur, ErreurKalan
from kalan.lecture.formats import Limites
from kalan.modeles import Document
from kalan.profils import Profil
from kalan.types import TypeAttendu

if sys.platform == "win32":
    type Tuyau = connection.PipeConnection[Any, Any]
else:
    type Tuyau = connection.Connection[Any, Any]

if TYPE_CHECKING:
    from kalan.appris import ModeleAppris
    from kalan.extraction.libre import LecteurLibre
    from kalan.manuscrit.glm import GlmOcr

_TYPES = TypeAdapter(list[TypeAttendu])
_REPOS = 300.0
"""Secondes sans travail avant de libérer la mémoire du modèle du manuscrit."""


@dataclass(frozen=True)
class Manuscrit:
    """Fichiers de GLM-OCR et de llama.cpp."""

    programme: Path
    modele: Path
    vision: Path
    gpu: bool = False


@dataclass(frozen=True)
class Outils:
    """Ce qu'un lecteur charge à son démarrage."""

    profil: Profil
    limites: Limites = field(default_factory=Limites)
    gliner: Path | None = None
    modeles: Path | None = None
    manuscrit: Manuscrit | None = None


@dataclass(frozen=True)
class Travail:
    dossier: Path
    """Contient le fichier en clair. Il est effacé dès la fin."""
    fichier: str
    types: bytes
    options: bytes
    corrections: Sequence[bytes] = ()
    precedent: bytes | None = None
    """Résultat de l'imprimé, pour la lecture du manuscrit."""


class Annule(Exception):
    """L'application n'attend plus ce document."""


Dire = Callable[..., None]
"""Annonce une étape, les pages lues ou l'image d'une page. Lève `Annule` s'il faut arrêter."""


class Traiteur(Protocol):
    def traiter(self, travail: Travail, dire: Dire) -> tuple[Resultat, bool]:
        """Le résultat, et vrai s'il reste du manuscrit à lire."""
        ...

    def au_repos(self) -> None: ...


Fabrique = Callable[[Outils], Traiteur]


class Imprime:
    """Lit, classe et extrait. Ses modèles restent en mémoire d'un document à l'autre."""

    def __init__(self, outils: Outils) -> None:
        from kalan.moteur import Kalan

        self._outils = outils
        self._kalan = Kalan(outils.profil, limites=outils.limites)
        self._modele: tuple[str, ModeleAppris] | None = None
        self._libre: LecteurLibre | None = _gliner(outils)

    def au_repos(self) -> None:
        """Rien à libérer."""

    def traiter(self, travail: Travail, dire: Dire) -> tuple[Resultat, bool]:
        from kalan import analyse, chaine
        from kalan.classement import decoupage

        types = _TYPES.validate_json(travail.types)
        options = Options.model_validate_json(travail.options)
        durees = _Durees()
        with durees.mesurer("lecture"):
            dire("lecture")
            document = self._kalan.lire(
                travail.dossier / travail.fichier,
                (lambda numero, image: dire("lecture", image=(numero, image)))
                if options.images or self._a_la_main(types, options)
                else None,
                lambda pages: dire("lecture", pages=pages),
            )
        if not types:
            return _resultat(document, None, durees), False
        aides = chaine.Aides(
            modele=self._appris(options.modele),
            exemples=lambda code: _exemples(travail.corrections, code) if options.memoire else (),
            libre=self._libre if options.sans_libelle else None,
        )
        dire("analyse")
        with durees.mesurer("analyse"):
            coupures = decoupage.chercher(document.pages, types, options.identifiants)
            lu = chaine.extraire(document, types, options.type_impose, aides)
            attendu = analyse.trouver(types, lu.type.valeur if lu.type else None)
            suite = attendu is not None and self._a_la_main([attendu], options)
            if attendu and not suite:
                # Avec du manuscrit, les contrôles attendent que tous les champs soient lus.
                lu = analyse.appliquer_controles(lu, attendu)
        resultat = _resultat(lu, attendu, durees)
        if options.identifiants:
            resultat.coupures = [Coupure(page=d.page, raison=d.raison) for d in coupures]
        return resultat, suite

    def _a_la_main(self, types: Sequence[TypeAttendu], options: Options) -> bool:
        ici = self._outils.manuscrit is not None and options.manuscrit
        return ici and any(t.avec_manuscrit for t in types)

    def _appris(self, empreinte: str | None) -> "ModeleAppris | None":
        from kalan import appris

        if empreinte is None or self._outils.modeles is None:
            return None
        if self._modele is None or self._modele[0] != empreinte:
            self._modele = None  # Libère l'ancien avant de charger le nouveau.
            try:
                lu = appris.charger(self._outils.modeles / empreinte, self._outils.profil.budget)
            except appris.ModeleIllisible:
                raise ErreurKalan(
                    CodeErreur.MODELE_INDISPONIBLE, "Le modèle appris ne se charge pas"
                ) from None
            self._modele = empreinte, lu
        return self._modele[1]


class ALaMain:
    """Lit l'écriture à la main, après l'imprimé."""

    def __init__(self, outils: Outils) -> None:
        self._outils = outils
        self._glm: GlmOcr | None = None
        self._dernier = 0.0

    def au_repos(self) -> None:
        if self._glm and time.monotonic() - self._dernier > _REPOS:
            self._glm.fermer()
            self._glm = None

    def traiter(self, travail: Travail, dire: Dire) -> tuple[Resultat, bool]:
        from kalan import analyse
        from kalan.manuscrit import LectureIndisponible, lecture

        avant = Resultat.model_validate_json(travail.precedent or b"")
        code = avant.document.type.valeur if avant.document.type else None
        attendu = next(t for t in _TYPES.validate_json(travail.types) if t.code == code)
        durees = _Durees(avant.durees_ms)

        def image(numero: int) -> bytes:
            dire("manuscrit")
            return (travail.dossier / f"page-{numero}.jpg").read_bytes()

        dire("manuscrit")
        with durees.mesurer("manuscrit"):
            try:
                lu = lecture.lire(avant.document, attendu, image, self._ouvrir())
            except LectureIndisponible:
                if self._glm:
                    self._glm.fermer()
                self._glm = None
                raise ErreurKalan(
                    CodeErreur.MODELE_INDISPONIBLE, "Le modèle du manuscrit ne répond pas"
                ) from None
            lu = analyse.appliquer_controles(lu, attendu)
        resultat = _resultat(lu, attendu, durees)
        resultat.coupures = avant.coupures
        return resultat, False

    def _ouvrir(self) -> "GlmOcr":
        from kalan.manuscrit.glm import GlmOcr

        self._dernier = time.monotonic()
        if self._glm is None:
            m = self._outils.manuscrit
            assert m is not None
            fils = self._outils.profil.budget
            self._glm = GlmOcr(m.programme, m.modele, m.vision, fils, m.gpu).__enter__()
        return self._glm


def travailler(tuyau: Tuyau, arreter: Event, fabrique: Fabrique, outils: Outils) -> None:
    """Boucle du processus. Le tuyau se ferme quand le service s'arrête."""
    # Ctrl+C arrive à tous les processus du terminal : seul le service décide de l'arrêt.
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    # Une bibliothèque peut écrire le texte d'un document dans son journal.
    logging.disable(logging.CRITICAL)
    try:
        traiteur = fabrique(outils)
    except Exception as erreur:
        _envoyer(tuyau, {"quoi": "panne", "genre": type(erreur).__name__})
        return
    _envoyer(tuyau, {"quoi": "pret"})
    with suppress(EOFError, OSError):
        while True:
            while not tuyau.poll(30):
                traiteur.au_repos()
            travail: Travail = tuyau.recv()
            _un(tuyau, arreter, traiteur, travail)


def _un(tuyau: Tuyau, arreter: Event, traiteur: Traiteur, travail: Travail) -> None:
    def dire(etape: str, pages: int | None = None, image: tuple[int, bytes] | None = None) -> None:
        if arreter.is_set():
            raise Annule
        if image:
            _envoyer(tuyau, {"quoi": "image", "numero": image[0]}, image[1])
        else:
            _envoyer(tuyau, {"quoi": "etape", "etape": etape, "pages": pages})

    # Les copies de travail de Kalan et de LibreOffice s'effacent avec le dossier du document.
    tempfile.tempdir = str(travail.dossier)
    try:
        resultat, suite = traiteur.traiter(travail, dire)
    except Annule:
        _envoyer(tuyau, {"quoi": "annule"})
    except ErreurKalan as erreur:
        if erreur.code is CodeErreur.MODELE_INDISPONIBLE:
            # Ce message peut citer un chemin du serveur.
            titre = "Un modèle nécessaire n'est pas disponible"
            _envoyer(tuyau, {"quoi": "echec", "code": erreur.code, "titre": titre, "encore": True})
        else:
            fin = {"code": erreur.code, "titre": erreur.message, "encore": False}
            _envoyer(tuyau, {"quoi": "echec", **fin})
    except (EOFError, BrokenPipeError):
        raise
    except Exception as erreur:
        # Le message peut contenir une donnée du document : seul son genre est gardé.
        fin = {"code": Code.ERREUR_INTERNE, "titre": "La lecture a échoué", "encore": True}
        _envoyer(tuyau, {"quoi": "echec", "genre": type(erreur).__name__, **fin})
    else:
        entete = {"quoi": "fini", "suite": suite, "pages": len(resultat.document.pages)}
        _envoyer(
            tuyau, entete | {"durees": resultat.durees_ms}, resultat.model_dump_json().encode()
        )
    finally:
        tempfile.tempdir = None


def _envoyer(tuyau: Tuyau, entete: dict[str, Any], corps: bytes = b"") -> None:
    tuyau.send_bytes(json.dumps(entete).encode() + b"\n" + corps)


def recevoir(tuyau: Tuyau) -> tuple[dict[str, Any], bytes]:
    entete, _, corps = tuyau.recv_bytes().partition(b"\n")
    lue: dict[str, Any] = json.loads(entete)
    return lue, corps


class _Durees:
    def __init__(self, avant: dict[str, int] | None = None) -> None:
        self.ms = dict(avant or {})

    def mesurer(self, etape: str) -> "_Chronometre":
        return _Chronometre(self.ms, etape)


class _Chronometre:
    def __init__(self, ms: dict[str, int], etape: str) -> None:
        self._ms, self._etape = ms, etape

    def __enter__(self) -> None:
        self._debut = time.perf_counter()

    def __exit__(self, *_: object) -> None:
        self._ms[self._etape] = round((time.perf_counter() - self._debut) * 1000)


def _gliner(outils: Outils) -> "LecteurLibre | None":
    if outils.gliner is None:
        return None
    from kalan.extraction.gliner import Gliner

    return Gliner(outils.gliner, outils.profil.budget)


def _exemples(corrections: Sequence[bytes], code: str) -> list[Any]:
    from kalan.extraction.memoire import Exemple

    lues = (Correction.model_validate_json(c) for c in corrections)
    return [Exemple(c.pages, c.places) for c in lues if c.type == code]


def _resultat(document: Document, attendu: TypeAttendu | None, durees: _Durees) -> Resultat:
    from kalan.controle import doutes

    trouves = doutes.chercher(document, attendu) if document.type else []
    return Resultat(
        id="",
        version_kalan=__version__,
        document=document,
        doutes=[Doute(message=d.message, champ=d.champ) for d in trouves],
        durees_ms=durees.ms,
    )
