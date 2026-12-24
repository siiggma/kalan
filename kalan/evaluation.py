"""Mesure la qualité sur des documents dont la bonne réponse est connue.

À côté de `facture-1.pdf`, le fichier `facture-1.pdf.json` contient
`{"type": "facture", "champs": {"numero_facture": "F-1"}}`.
"""

from collections.abc import Callable, Iterable, Sequence
from pathlib import Path

from pydantic import BaseModel, ConfigDict

from kalan import analyse
from kalan.controle import doutes
from kalan.modeles import Document
from kalan.types import TypeAttendu


class Reponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    champs: dict[str, str] = {}
    """Un champ absent du document est vide : inventer une valeur est une erreur."""


class Mesure(BaseModel):
    type: str
    documents: int = 0
    types_exacts: int = 0
    champs: int = 0
    champs_exacts: int = 0
    sans_intervention: int = 0
    erreurs_invisibles: int = 0
    """Documents faux que rien n'a signalé. Ils arriveraient tels quels dans la GED."""


def jeu(dossier: Path) -> Iterable[tuple[Path, Reponse]]:
    for reponse in sorted(dossier.rglob("*.json")):
        fichier = reponse.with_suffix("")
        if fichier.is_file():
            yield fichier, Reponse.model_validate_json(reponse.read_text(encoding="utf-8-sig"))


def evaluer(
    exemples: Iterable[tuple[Path, Reponse]],
    types: Sequence[TypeAttendu],
    lire: Callable[[Path], Document],
) -> list[Mesure]:
    mesures: dict[str, Mesure] = {}
    for fichier, reponse in exemples:
        mesure = mesures.setdefault(reponse.type, Mesure(type=reponse.type))
        document = analyse.analyser(lire(fichier), types)
        code = document.type.valeur if document.type else None
        lus = {c.cle: c.valeur or "" for c in document.champs}
        exacts = [lus.get(cle, "") == valeur for cle, valeur in reponse.champs.items()]
        juste = code == reponse.type and all(exacts)
        passe = not doutes.chercher(document, analyse.trouver(types, code))
        mesure.documents += 1
        mesure.types_exacts += code == reponse.type
        mesure.champs += len(exacts)
        mesure.champs_exacts += sum(exacts)
        mesure.sans_intervention += passe
        mesure.erreurs_invisibles += passe and not juste
    return list(mesures.values())
