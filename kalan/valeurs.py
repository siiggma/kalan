"""Formes acceptées pour une valeur, et forme gardée ensuite."""

import re
from collections.abc import Collection
from datetime import date
from decimal import Decimal, InvalidOperation
from enum import StrEnum

from kalan.texte import simplifier


class GenreChamp(StrEnum):
    TEXTE = "texte"
    NUMERO = "numero"
    MONTANT = "montant"
    DATE = "date"
    LISTE = "liste"
    OUI_NON = "oui_non"


class ValeurRefusee(ValueError):
    """La valeur n'a pas la bonne forme. Le message est montré à la personne."""


_DATES = (
    re.compile(r"(?P<j>\d{1,2})[/. -](?P<m>\d{1,2})[/. -](?P<a>\d{4})"),
    re.compile(r"(?P<a>\d{4})-(?P<m>\d{1,2})-(?P<j>\d{1,2})"),
    re.compile(r"(?P<j>\d{2})(?P<m>\d{2})(?P<a>\d{4})"),
)
_CONTROLE = re.compile(r"[\x00-\x1f\x7f]+")
_OUI_NON = {"oui": "oui", "o": "oui", "yes": "oui", "non": "non", "n": "non", "no": "non"}


def normaliser(genre: GenreChamp, saisie: str, options: Collection[str] = ()) -> str:
    """Rend la forme gardée dans la base, ou refuse. Une valeur n'est jamais devinée."""
    texte = _CONTROLE.sub(" ", saisie).strip()
    if not texte:
        return ""
    match genre:
        case GenreChamp.DATE:
            return _date(texte).isoformat()
        case GenreChamp.MONTANT:
            return format(_montant(texte), "f")
        case GenreChamp.OUI_NON:
            if texte.lower() not in _OUI_NON:
                raise ValeurRefusee("Répondre par oui ou par non")
            return _OUI_NON[texte.lower()]
        case GenreChamp.LISTE:
            for option in options:
                if simplifier(option) == simplifier(texte):
                    return option
            raise ValeurRefusee("Cette valeur n'est pas dans la liste")
        case GenreChamp.NUMERO:
            # Un numéro peut commencer par zéro et contenir des lettres : ce n'est pas un nombre.
            return re.sub(r"\s+", " ", texte)
        case _:
            return texte


def _date(texte: str) -> date:
    for forme in _DATES:
        if trouve := forme.fullmatch(texte):
            try:
                return date(int(trouve["a"]), int(trouve["m"]), int(trouve["j"]))
            except ValueError:
                break
    raise ValeurRefusee("Date attendue, par exemple 24/12/2026")


def _montant(texte: str) -> Decimal:
    compact = re.sub(r"[\s\u202f\u00a0']", "", texte)
    if re.fullmatch(r"[+-]?\d{1,3}(?:(?:\.\d{3}){2,}|(?:,\d{3}){2,})", compact):
        # « 1.500.000 » : le même signe revient, il sépare donc les milliers.
        return Decimal(re.sub("[.,]", "", compact))
    dernier = max(compact.rfind(","), compact.rfind("."))
    entier, decimales = (
        (compact, "") if dernier < 0 else (compact[:dernier], compact[dernier + 1 :])
    )
    milliers = re.fullmatch(r"[+-]?\d{1,3}(?:[.,]\d{3})+", entier)
    # « 1.234 » veut dire mille deux cent trente-quatre ou un et des poussières : on demande.
    ambigu = dernier >= 0 and len(decimales) == 3 and entier.lstrip("+-") not in ("", "0")
    if ambigu or not (milliers or re.fullmatch(r"[+-]?\d+", entier)):
        raise ValeurRefusee("Montant attendu, par exemple 1500,00")
    try:
        return Decimal(re.sub("[.,]", "", entier) + (f".{decimales}" if decimales else ""))
    except InvalidOperation:
        raise ValeurRefusee("Montant attendu, par exemple 1500,00") from None
