"""Trouve des montants sans libellé, quand un calcul et un taux connus les relient.

Sur une facture, HT + TVA = TTC et TVA = HT x taux. Trois montants imprimés qui respectent les deux
égalités, seuls dans tout le document, sont presque toujours les bons.
"""

import re
from collections.abc import Iterator, Sequence
from decimal import Decimal

from kalan.extraction.regles import MOTIFS, isoler
from kalan.modeles import Champ, Document, Mot, Page
from kalan.texte import lignes
from kalan.types import Calcul, TypeAttendu
from kalan.valeurs import GenreChamp, ValeurRefusee, normaliser

NOM = "calcul"
AUTRE_VALEUR = "Le calcul donne un autre montant"
_SCORE = 0.95
_MAXIMUM = 400
"""Montants différents. Au-delà, un relevé donnerait trop de hasards, et trop de temps."""
# « 10 » est une quantité ou une date, pas un total : il faut des centimes ou des milliers.
_ECRITURE = re.compile(r"[.,]\d{2}$|\d[ .,\u202f\u00a0']\d{3}")

_Trio = tuple[Decimal, Decimal, Decimal]


def completer(document: Document, attendu: TypeAttendu) -> Document:
    regles = [r for r in attendu.controles if isinstance(r, Calcul) and _utile(r)]
    if not regles:
        return document
    places = _montants(document.pages)
    champs = {c.cle: c for c in document.champs}
    for regle in regles:
        trios = list(_trios(places, regle.taux)) if len(places) <= _MAXIMUM else []
        if len(trios) != 1:
            continue
        for cle, montant in zip((*regle.plus, regle.total), trios[0], strict=True):
            demande = attendu.champ(cle)
            if demande and cle in champs and not demande.manuscrit:
                champs[cle] = _choisir(champs[cle], montant, places[montant], demande.seuil)
    return document.model_copy(update={"champs": [champs[c.cle] for c in document.champs]})


def _utile(regle: Calcul) -> bool:
    return bool(regle.taux) and len({*regle.plus, regle.total}) == 3 and not regle.moins


def _choisir(champ: Champ, montant: Decimal, mots: Sequence[Mot], seuil: float) -> Champ:
    sur = champ.valeur is not None and champ.raison is None
    if champ.valeur is not None and Decimal(champ.valeur) == montant:
        return champ.model_copy(update={"raison": None, "score": max(champ.score or 0, _SCORE)})
    if sur and (champ.score or 0) >= seuil:
        # Un acompte ou une remise peut expliquer l'écart : une personne choisit.
        return champ.model_copy(update={"raison": AUTRE_VALEUR})
    return champ.model_copy(
        update={
            "texte_lu": " ".join(m.texte for m in mots),
            "valeur": format(montant, "f"),
            "mots": [m.id for m in mots],
            "modele": NOM,
            "score": _SCORE,
            "raison": None,
        }
    )


def _montants(pages: Sequence[Page]) -> dict[Decimal, list[Mot]]:
    """Le dernier endroit est gardé : les totaux sont en bas."""
    trouves: dict[Decimal, list[Mot]] = {}
    for page in pages:
        for ligne in lignes(page):
            for lu in re.finditer(MOTIFS[GenreChamp.MONTANT], ligne.texte):
                mots = ligne.mots(*lu.span())
                if not _ECRITURE.search(lu[0]) or any(m.manuscrit for m in mots):
                    continue
                try:
                    texte = isoler(GenreChamp.MONTANT, lu[0])
                    montant = Decimal(normaliser(GenreChamp.MONTANT, texte))
                except ValeurRefusee:
                    continue
                if montant > 0:
                    trouves[montant] = mots
    return trouves


def _trios(places: dict[Decimal, list[Mot]], taux: Sequence[Decimal]) -> Iterator[_Trio]:
    for base in places:
        for taxe in places:
            total = base + taxe
            # Le franc CFA n'a pas de centimes : la taxe est alors arrondie à l'unité.
            entiers = base == base.to_integral_value() and taxe == taxe.to_integral_value()
            ecart = Decimal(1) if entiers else Decimal("0.05")
            if total in places and any(abs(base * t / 100 - taxe) <= ecart for t in taux):
                yield base, taxe, total
