"""Recherches réglées par une personne, sur toute la page et sans libellé."""

import re
from collections.abc import Iterator
from datetime import date
from decimal import Decimal

import regex

from kalan.extraction import dates
from kalan.extraction.conversion import DELAI
from kalan.texte import Ligne
from kalan.types import (
    ParDate,
    ParMontant,
    ParMotif,
    ParSignes,
    ParTelephone,
    Recherche,
)
from kalan.valeurs import GenreChamp, ValeurRefusee, normaliser

_TELEPHONE = re.compile(r"(?<![\w+])(?:\+|00)?\d(?:[ .\-/()]{0,2}\d){3,18}(?!\w)")
_MAXIMUM = 200
"""Réponses par ligne. Au-delà, le réglage ne sert à rien."""

Lue = tuple[int, int, str | None]
"""Début, fin, et langue qui fixe l'ordre d'une date."""


def reperer(ligne: Ligne, voulue: Recherche, motif_montant: str) -> Iterator[Lue]:
    """Où la recherche trouve une réponse dans la ligne."""
    match voulue:
        case ParMotif():
            yield from _motif(ligne, voulue.motif, voulue.mot_entier, voulue.casse)
        case ParSignes():
            yield from _motif(ligne, _suite(voulue), True, True)
        case ParDate():
            yield from _dates(ligne, voulue)
        case ParMontant():
            yield from _montants(ligne, voulue, motif_montant)
        case ParTelephone():
            for lu in _TELEPHONE.finditer(ligne.texte):
                if _numero_juste(lu[0], voulue):
                    yield *lu.span(), None


def _motif(ligne: Ligne, motif: str, entier: bool, casse: bool) -> Iterator[Lue]:
    motif = motif.removeprefix("^").removesuffix("$")
    if entier:
        # « FR-2026 » n'est pas une réponse quand « FR-2026-0042 » est écrit.
        motif = rf"(?<!\w)(?<!\w[-/.,])(?:{motif})(?!\w|[-/.,]\w)"
    try:
        trouves = regex.finditer(
            motif, ligne.texte, flags=0 if casse else regex.IGNORECASE, timeout=DELAI
        )
        for nombre, lu in enumerate(trouves):
            if nombre == _MAXIMUM:
                return
            if lu.end() > lu.start():
                yield lu.start(), lu.end(), None
    except TimeoutError:
        return


def _suite(voulue: ParSignes) -> str:
    permis = "".join(
        signes
        for signes, garde in (
            (r"\d", voulue.chiffres),
            (r"\p{Lu}", voulue.majuscules),
            (r"\p{Ll}", voulue.minuscules),
        )
        if garde
    )
    autres = "".join(re.escape(c) for c in voulue.autres)
    return rf"[{permis}{autres}]{{{voulue.mini},{voulue.maxi}}}"


def _dates(ligne: Ligne, voulue: ParDate) -> Iterator[Lue]:
    langue = {"jour_mois": "fr", "mois_jour": dates.MOIS_JOUR}.get(voulue.ordre)
    depuis = 0
    while place := dates.reperer(ligne.simple, depuis, len(ligne.simple)):
        depuis = max(place[1], depuis + 1)
        try:
            lue = date.fromisoformat(dates.lire(ligne.texte[slice(*place)], langue)[0])
        except ValeurRefusee:
            continue
        if (voulue.du is None or lue >= voulue.du) and (voulue.au is None or lue <= voulue.au):
            yield *place, langue


def _montants(ligne: Ligne, voulue: ParMontant, motif: str) -> Iterator[Lue]:
    for lu in re.finditer(motif, ligne.texte):
        try:
            montant = Decimal(normaliser(GenreChamp.MONTANT, lu[0]))
        except ValeurRefusee:
            continue
        decimales = -int(montant.as_tuple().exponent)
        if voulue.decimales is not None and decimales != voulue.decimales:
            continue
        if voulue.mini is not None and montant < voulue.mini:
            continue
        if voulue.maxi is not None and montant > voulue.maxi:
            continue
        if voulue.devise and not _a_la_devise(ligne.texte, lu.span(), voulue.devise):
            continue
        yield *lu.span(), None


def _a_la_devise(texte: str, place: tuple[int, int], devise: str) -> bool:
    def serre(partie: str) -> str:
        return re.sub(r"\s", "", partie).casefold()

    voulue = serre(devise)
    return serre(texte[place[1] :]).startswith(voulue) or serre(texte[: place[0]]).endswith(voulue)


def _numero_juste(texte: str, voulue: ParTelephone) -> bool:
    chiffres = re.sub(r"\D", "", texte)
    international = texte.startswith(("+", "00"))
    chiffres = chiffres.removeprefix("00") if texte.startswith("00") else chiffres
    indicatif = voulue.indicatif.removeprefix("+")
    if indicatif and international:
        if not chiffres.startswith(indicatif):
            return False
        chiffres = chiffres.removeprefix(indicatif)
    if voulue.chiffres is None:
        return 7 <= len(chiffres) <= 15
    # Sans indicatif réglé, « +225 07… » garde le sien : la fin du numéro suffit.
    return len(chiffres) == voulue.chiffres or (
        international and not indicatif and voulue.chiffres < len(chiffres) <= voulue.chiffres + 4
    )
