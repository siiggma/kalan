"""Un document passe sans intervention seulement si cette liste est vide."""

from kalan.modeles import Document
from kalan.types import TypeAttendu


def chercher(document: Document, attendu: TypeAttendu | None) -> list[str]:
    doutes = [f"Page {p.numero} : {p.erreur.message}" for p in document.pages if p.erreur]
    reconnu = document.type
    if attendu is None or reconnu is None or reconnu.valeur is None:
        return [*doutes, "Type de document non reconnu"]
    if reconnu.raison or reconnu.score < attendu.seuil:
        doutes.append(f"Type à confirmer : {reconnu.raison or 'score trop faible'}")
    for lu in document.champs:
        champ = attendu.champ(lu.cle)
        if champ is None:
            continue
        if lu.valeur is None:
            # Un champ facultatif absent est normal. Un texte lu mais refusé ne l'est pas.
            if champ.obligatoire or lu.texte_lu:
                doutes.append(f"{champ.nom} : {lu.raison or 'valeur absente'}")
        elif lu.raison:
            doutes.append(f"{champ.nom} : {lu.raison}")
        elif lu.origine == "recuperation" and (lu.score or 0) < champ.seuil:
            doutes.append(f"{champ.nom} : lecture peu sûre")
    doutes += [c.message for c in document.controles if c.gravite == "bloquant"]
    if any(m.manuscrit for p in document.pages for m in p.mots):
        doutes.append("Le document contient du manuscrit")
    if attendu.toujours_verifier:
        doutes.append("Ce type est toujours vérifié par une personne")
    return list(dict.fromkeys(doutes))
