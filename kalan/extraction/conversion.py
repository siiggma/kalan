"""Du texte lu à la valeur du champ."""

import regex

from kalan.extraction import dates
from kalan.types import ChampAttendu
from kalan.valeurs import GenreChamp, ValeurRefusee, normaliser

DELAI = 0.5
"""Secondes. Une expression mal écrite peut demander un temps presque infini."""


def respecte(motif: str, valeur: str) -> bool:
    try:
        return regex.fullmatch(motif, valeur, timeout=DELAI) is not None
    except TimeoutError:
        return False


def convertir(champ: ChampAttendu, texte: str, langue: str | None) -> tuple[str | None, str | None]:
    """Valeur, puis raison du doute ou du refus. Une valeur refusée est vide."""
    raison: str | None = None
    try:
        if champ.genre is GenreChamp.DATE:
            valeur, raison = dates.lire(texte, langue)
        else:
            valeur = normaliser(champ.genre, texte, champ.options)
    except ValeurRefusee as refus:
        return None, str(refus)
    if valeur and champ.forme and not respecte(champ.forme, valeur):
        return None, "La valeur lue n'a pas la forme attendue"
    return valeur or None, raison
