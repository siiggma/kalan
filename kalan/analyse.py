"""Classe un document, extrait ses champs et les contrôle, avec un seul moteur.

Pour la suite complète des moteurs, voir `chaine`.
"""

from collections.abc import Sequence
from dataclasses import replace

from kalan.classement import Classeur, variantes
from kalan.classement.regles import INTERDIT, ClasseurRegles, interdit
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
        reconnu = _classer(document, types, classeur or ClasseurRegles())
    attendu = trouver(types, reconnu.valeur)
    if attendu and attendu.variantes:
        variante, doute = variantes.choisir(document.pages, attendu)
        attendu = variantes.appliquer(attendu, variante)
        reconnu = reconnu.model_copy(update={"variante": variante.code if variante else None})
        if doute:
            alertes = [*document.avertissements, doute]
            document = document.model_copy(update={"avertissements": alertes})
    if attendu is None:
        return document.model_copy(update={"type": reconnu, "champs": [], "controles": []})
    champs = (extracteur or ExtracteurRegles()).extraire(document.pages, attendu)
    lu = document.model_copy(update={"type": reconnu, "champs": champs})
    return appliquer_controles(lu, attendu, contexte)


def _classer(document: Document, types: Sequence[TypeAttendu], classeur: Classeur) -> TypeReconnu:
    permis = [t for t in types if not interdit(document.pages, t)]
    reconnu = classeur.classer(document.pages, permis)
    if reconnu.valeur is None and len(permis) < len(types):
        return reconnu.model_copy(update={"raison": INTERDIT})
    return reconnu


def appliquer_controles(
    document: Document, attendu: TypeAttendu, contexte: Contexte | None = None
) -> Document:
    contexte = replace(contexte or Contexte(), tableaux=lignes_des_tableaux(document))
    bilan = controler(attendu, {c.cle: c.valeur or "" for c in document.champs}, contexte)
    return document.model_copy(
        update={
            "champs": [_modifier(c, bilan.modifies) for c in document.champs],
            "controles": bilan.controles,
        }
    )


def lignes_des_tableaux(document: Document) -> dict[str, list[dict[str, str]]]:
    """Valeurs des tableaux réglés, ligne par ligne."""
    return {
        t.cle: [
            {c.cle: x.valeur or "" for c, x in zip(t.colonnes, ligne, strict=True) if c.cle}
            for ligne in t.lignes
        ]
        for t in document.tableaux
        if t.cle
    }


def trouver(types: Sequence[TypeAttendu], code: str | None) -> TypeAttendu | None:
    return next((t for t in types if t.code == code), None)


def retenu(types: Sequence[TypeAttendu], document: Document) -> TypeAttendu | None:
    """Le type du document, avec les réglages de sa variante."""
    if document.type is None or (attendu := trouver(types, document.type.valeur)) is None:
        return None
    code = document.type.variante
    variante = next((v for v in attendu.variantes if v.code == code), None)
    return variantes.appliquer(attendu, variante)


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
