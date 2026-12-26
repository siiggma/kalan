"""Un document passe sans intervention seulement si cette liste est vide."""

from dataclasses import dataclass

from kalan.manuscrit import A_LIRE, ILLISIBLE
from kalan.modeles import Champ, Document
from kalan.types import ChampAttendu, TypeAttendu


@dataclass(frozen=True)
class Doute:
    message: str
    champ: str | None = None
    """Clé du champ à regarder. Vide quand le doute porte sur le document entier."""


def chercher(document: Document, attendu: TypeAttendu | None) -> list[Doute]:
    doutes = [Doute(f"Page {p.numero} : {p.erreur.message}") for p in document.pages if p.erreur]
    reconnu = document.type
    if attendu is None or reconnu is None or reconnu.valeur is None:
        return [*doutes, Doute("Type de document non reconnu")]
    if reconnu.raison or reconnu.score < attendu.seuil:
        doutes.append(Doute(f"Type à confirmer : {reconnu.raison or 'score trop faible'}"))
    for lu in document.champs:
        champ = attendu.champ(lu.cle)
        message = _sur_un_champ(champ, lu) if champ else None
        if champ and message:
            doutes.append(Doute(f"{champ.nom} : {message}", champ.cle))
    doutes += [
        Doute(c.message, c.champs[-1] if c.champs else None)
        for c in document.controles
        if c.gravite == "bloquant"
    ]
    if attendu.avec_manuscrit or any(m.manuscrit for p in document.pages for m in p.mots):
        doutes.append(Doute("Le document contient du manuscrit"))
    if attendu.toujours_verifier:
        doutes.append(Doute("Ce type est toujours vérifié par une personne"))
    return list(dict.fromkeys(doutes))


def _sur_un_champ(champ: ChampAttendu, lu: Champ) -> str | None:
    if champ.manuscrit and lu.origine == "recuperation" and (lu.valeur or lu.texte_lu):
        return lu.raison or "écrit à la main, à confirmer"
    if lu.raison in (A_LIRE, ILLISIBLE) or (champ.sur_image and lu.origine == "recuperation"):
        # Même facultatif : quelque chose est peut-être écrit, et personne ne l'a lu.
        return lu.raison or "lu sur l'image, à confirmer"
    if lu.valeur is None:
        # Un champ facultatif absent est normal. Un texte lu mais refusé ne l'est pas.
        return lu.raison or "valeur absente" if champ.obligatoire or lu.texte_lu else None
    if lu.raison:
        return lu.raison
    if lu.origine == "recuperation" and (lu.score or 0) < champ.seuil:
        return "lecture peu sûre"
    return None
