"""Trouve des montants sans libellé, quand un calcul et un taux connus les relient.

Sur une facture, HT + TVA = TTC et TVA = HT x taux. Trois montants imprimés qui respectent les deux
égalités, seuls dans tout le document, sont presque toujours les bons.
"""

import re
from collections.abc import Iterator, Mapping, Sequence
from decimal import Decimal, InvalidOperation

from kalan.extraction.regles import MOTIFS, isoler
from kalan.modeles import Champ, Document, Mot, Page
from kalan.texte import Ligne, lignes
from kalan.types import Calcul, TypeAttendu
from kalan.valeurs import GenreChamp, ValeurRefusee, normaliser

NOM = "calcul"
AUTRE_VALEUR = "Le calcul donne un autre montant"
_SCORE = 0.95
_MAXIMUM = 400
"""Montants différents. Au-delà, un relevé donnerait trop de hasards, et trop de temps."""
# « 10 » est une quantité ou une date, pas un total : il faut des centimes ou des milliers.
_ECRITURE = re.compile(r"[.,]\d{2}$|\d[ .,\u202f\u00a0']\d{3}")
_LIGNE_DE_TAXE = re.compile(
    r"(?:^|\t)(?:total |montant )?t\.?v\.?a\.?\s*(?:a |de )?\s*\(?(\d{1,2}(?:[.,]\d{1,2})?)\s*%\)?"
)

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
            champs |= _plusieurs_taux(document.pages, attendu, regle, champs)
            continue
        for cle, montant in zip(_cles(regle), trios[0], strict=True):
            demande = attendu.champ(cle)
            if demande and cle in champs and not demande.manuscrit:
                champs[cle] = _choisir(champs[cle], montant, places[montant], demande.seuil)
    return document.model_copy(update={"champs": [champs[c.cle] for c in document.champs]})


def _plusieurs_taux(
    pages: Sequence[Page], attendu: TypeAttendu, regle: Calcul, champs: Mapping[str, Champ]
) -> dict[str, Champ]:
    """« TVA 20 % sur 500,00 » : la base n'est pas la taxe. La somme des taxes relie HT et TTC."""
    if any(d and d.genre is not GenreChamp.MONTANT for d in map(attendu.champ, _cles(regle))):
        return {}
    base, taxe = (champs.get(c) for c in regle.plus)
    total, demande = champs.get(regle.total), attendu.champ(regle.plus[1])
    if not (base and taxe and total and base.valeur and total.valeur and demande):
        return {}
    lues = _taxes(pages, regle.taux)
    voulue = Decimal(total.valeur) - Decimal(base.valeur)
    if not lues or demande.manuscrit or voulue != sum(m for m, _ in lues):
        return {}
    mots = [mot for _, porteurs in lues for mot in porteurs]
    somme = _choisir(taxe.model_copy(update={"valeur": None}), voulue, mots, demande.seuil)
    texte = " + ".join(" ".join(m.texte for m in porteurs) for _, porteurs in lues)
    surs = {
        c.cle: c.model_copy(update={"raison": None, "score": max(c.score or 0, _SCORE)})
        for c in (base, total)
    }
    return surs | {taxe.cle: somme.model_copy(update={"texte_lu": texte})}


def _taxes(pages: Sequence[Page], taux: Sequence[Decimal]) -> list[tuple[Decimal, list[Mot]]]:
    """Le dernier montant de chaque ligne « TVA … % » : la base est imprimée avant la taxe."""
    lues = []
    for page in pages:
        for ligne in lignes(page):
            entete = _LIGNE_DE_TAXE.search(ligne.simple)
            if entete is None or Decimal(entete[1].replace(",", ".")) not in taux:
                continue
            montants = _montants_de(ligne, entete.end())
            if montants:
                lues.append(montants[-1])
    return lues


def _cles(regle: Calcul) -> list[str]:
    return [*regle.plus, regle.total]


def _utile(regle: Calcul) -> bool:
    return bool(regle.taux) and len(set(_cles(regle))) == 3 and not regle.moins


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
    return {
        montant: mots
        for page in pages
        for ligne in lignes(page)
        for montant, mots in _montants_de(ligne)
    }


def _montants_de(ligne: Ligne, debut: int = 0) -> list[tuple[Decimal, list[Mot]]]:
    trouves = []
    for place in places(ligne, debut):
        mots = ligne.mots(*place)
        montant = nombre(isoler(GenreChamp.MONTANT, ligne.texte[slice(*place)]))
        if montant and montant > 0 and not any(m.manuscrit for m in mots):
            trouves.append((montant, mots))
    return trouves


def places(ligne: Ligne, debut: int = 0) -> Iterator[tuple[int, int]]:
    """Où des montants sont écrits dans la ligne."""
    for lu in re.compile(MOTIFS[GenreChamp.MONTANT]).finditer(ligne.texte, debut):
        if _ECRITURE.search(lu[0]):
            yield lu.span()


def nombre(texte: str) -> Decimal | None:
    try:
        return Decimal(normaliser(GenreChamp.MONTANT, texte))
    except (ValeurRefusee, InvalidOperation):
        return None


def _trios(places: dict[Decimal, list[Mot]], taux: Sequence[Decimal]) -> Iterator[_Trio]:
    for base in places:
        for taxe in places:
            total = base + taxe
            # Le franc CFA n'a pas de centimes : la taxe est alors arrondie à l'unité.
            entiers = base == base.to_integral_value() and taxe == taxe.to_integral_value()
            ecart = Decimal(1) if entiers else Decimal("0.05")
            if total in places and any(abs(base * t / 100 - taxe) <= ecart for t in taux):
                yield base, taxe, total
