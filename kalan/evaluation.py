"""Mesure la qualité sur des documents dont la bonne réponse est connue.

À côté de `facture-1.pdf`, le fichier `facture-1.pdf.json` contient
`{"type": "facture", "champs": {"numero_facture": "F-1"}}`.
"""

import time
from collections.abc import Iterable, Iterator, Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from kalan import analyse, chaine
from kalan.appris import ModeleAppris
from kalan.client import KalanEngine
from kalan.contrat import Options
from kalan.controle import doutes
from kalan.extraction.libre import LecteurLibre
from kalan.modeles import Document
from kalan.types import TypeAttendu


class Reponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    champs: dict[str, str] = {}
    """Un champ absent du document est vide : inventer une valeur est une erreur."""


class MesureChamp(BaseModel):
    cle: str
    total: int = 0
    exacts: int = 0


class Mesure(BaseModel):
    type: str
    documents: int = 0
    pages: int = 0
    secondes: float = 0
    """Temps du classement et de l'extraction, sans l'OCR. Par le service : tout, l'OCR compris."""
    types_exacts: int = 0
    champs: int = 0
    champs_exacts: int = 0
    sans_intervention: int = 0
    erreurs_invisibles: int = 0
    """Documents faux que rien n'a signalé. Ils arriveraient tels quels dans la GED."""
    par_champ: list[MesureChamp] = []


_Fait = tuple[Document, Reponse, float]
"""Document analysé, bonne réponse, et temps passé."""


def jeu(dossier: Path) -> Iterator[tuple[Path, Reponse]]:
    for reponse in sorted(dossier.rglob("*.json")):
        fichier = reponse.with_suffix("")
        if fichier.is_file():
            yield fichier, Reponse.model_validate_json(reponse.read_text(encoding="utf-8-sig"))


def evaluer(
    exemples: Iterable[tuple[Document, Reponse]],
    types: Sequence[TypeAttendu],
    modele: ModeleAppris | None = None,
    libre: LecteurLibre | None = None,
) -> list[Mesure]:
    """Les documents sont déjà lus, mais pas encore analysés. La chaîne est celle du service.

    La mémoire des corrections n'est pas mesurée : elle dépend de l'ordre d'arrivée des documents.
    """
    aides = chaine.Aides(modele=modele, libre=libre)

    def analyser() -> Iterator[_Fait]:
        for lu, reponse in exemples:
            debut = time.perf_counter()
            document = chaine.analyser(lu, types, aides=aides)
            yield document, reponse, time.perf_counter() - debut

    return _mesurer(analyser(), types)


def evaluer_service(
    kalan: KalanEngine, dossier: Path, types: Sequence[TypeAttendu], options: Options
) -> list[Mesure]:
    """Mesure un service en marche, avec ses modèles et ses réglages, comme une application."""

    def demander() -> Iterator[_Fait]:
        for fichier, reponse in jeu(dossier):
            debut = time.perf_counter()
            document = kalan.lire(fichier, types, options=options).document
            yield document, reponse, time.perf_counter() - debut

    return _mesurer(demander(), types)


def _mesurer(faits: Iterable[_Fait], types: Sequence[TypeAttendu]) -> list[Mesure]:
    mesures: dict[str, Mesure] = {}
    for document, reponse, secondes in faits:
        mesure = mesures.setdefault(reponse.type, Mesure(type=reponse.type))
        mesure.secondes += secondes
        mesure.pages += len(document.pages)
        code = document.type.valeur if document.type else None
        lus = {c.cle: c.valeur or "" for c in document.champs}
        exacts = {cle: lus.get(cle, "") == valeur for cle, valeur in reponse.champs.items()}
        juste = code == reponse.type and all(exacts.values())
        passe = not doutes.chercher(document, analyse.trouver(types, code))
        mesure.documents += 1
        mesure.types_exacts += code == reponse.type
        mesure.champs += len(exacts)
        mesure.champs_exacts += sum(exacts.values())
        for cle, exact in exacts.items():
            _compter(mesure, cle, exact)
        mesure.sans_intervention += passe
        mesure.erreurs_invisibles += passe and not juste
    return list(mesures.values())


def _compter(mesure: Mesure, cle: str, exact: bool) -> None:
    champ = next((c for c in mesure.par_champ if c.cle == cle), None)
    if champ is None:
        champ = MesureChamp(cle=cle)
        mesure.par_champ.append(champ)
    champ.total += 1
    champ.exacts += exact
