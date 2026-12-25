"""Classe un document, extrait ses champs et les contrôle, avec un seul moteur.

Pour la suite complète des moteurs, voir `chaine`.
"""

from collections.abc import Sequence

from kalan.classement import Classeur
from kalan.classement.regles import ClasseurRegles
from kalan.controle.regles import Contexte, controler
from kalan.extraction import Extracteur
from kalan.extraction.regles import ExtracteurRegles
from kalan.modeles import Champ, Document, TypeReconnu
from kalan.types import TypeAttendu


def analyser(
    document: Document,
    types: Sequence[TypeAttendu],
    type_impose: str | None = None,
    contexte: Contexte | None = None,
    classeur: Classeur | None = None,
    extracteur: Extracteur | None = None,
) -> Document:
    """Rend un nouveau document. `type_impose` vient d'une personne : il n'est pas discuté."""
    if type_impose:
        reconnu = TypeReconnu(valeur=type_impose, score=1, modele="manuel")
    else:
        reconnu = (classeur or ClasseurRegles()).classer(document.pages, types)
    attendu = trouver(types, reconnu.valeur)
    if attendu is None:
        return document.model_copy(update={"type": reconnu, "champs": [], "controles": []})
    champs = (extracteur or ExtracteurRegles()).extraire(document.pages, attendu)
    lu = document.model_copy(update={"type": reconnu, "champs": champs})
    return appliquer_controles(lu, attendu, contexte)


def appliquer_controles(
    document: Document, attendu: TypeAttendu, contexte: Contexte | None = None
) -> Document:
    bilan = controler(attendu, {c.cle: c.valeur or "" for c in document.champs}, contexte)
    return document.model_copy(
        update={
            "champs": [_modifier(c, bilan.modifies) for c in document.champs],
            "controles": bilan.controles,
        }
    )


def trouver(types: Sequence[TypeAttendu], code: str | None) -> TypeAttendu | None:
    return next((t for t in types if t.code == code), None)


def _modifier(champ: Champ, modifies: dict[str, str]) -> Champ:
    if champ.cle not in modifies or modifies[champ.cle] == (champ.valeur or ""):
        return champ
    return champ.model_copy(
        update={
            "valeur": modifies[champ.cle] or None,
            "origine": "script",
            "modele": None,
            "raison": None,
        }
    )
