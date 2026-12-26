"""Dates écrites en chiffres ou en lettres, en français et en anglais."""

import re
from datetime import date

from kalan.texte import simplifier
from kalan.valeurs import ValeurRefusee

_MOIS = {
    nom: numero
    for numero, noms in enumerate(
        (
            "janvier january janv jan",
            "fevrier february fevr feb",
            "mars march mar",
            "avril april avr apr",
            "mai may",
            "juin june jun",
            "juillet july juil jul",
            "aout august aug",
            "septembre september sept sep",
            "octobre october oct",
            "novembre november nov",
            "decembre december dec",
        ),
        1,
    )
    for nom in noms.split()
}
_NOMS = "|".join(sorted(_MOIS, key=len, reverse=True))
_FORMES = [
    re.compile(motif)
    for motif in (
        r"(?<!\d)(?P<a>\d{4})[-/.](?P<m>\d{1,2})[-/.](?P<j>\d{1,2})(?!\d)",
        r"(?<!\d)(?P<x>\d{1,2}) ?[-/.] ?(?P<y>\d{1,2}) ?[-/.] ?(?P<a>\d{4}|\d{2})(?!\d)",
        rf"(?<!\d)(?P<j>\d{{1,2}})(?:er|st|nd|rd|th)?[ -](?P<nom>{_NOMS})\.?,?[ -]"
        r"(?P<a>\d{4})(?!\d)",
        rf"(?<!\w)(?P<nom>{_NOMS})\.? (?P<j>\d{{1,2}})(?:st|nd|rd|th)?,? (?P<a>\d{{4}})(?!\d)",
    )
]


MOIS_JOUR = "mois_jour"
"""À la place de la langue : une personne a dit que le mois est écrit avant le jour."""


def reperer(simple: str, debut: int, fin: int) -> tuple[int, int] | None:
    trouves = [t for forme in _FORMES if (t := forme.search(simple, debut, fin))]
    return min(trouves, key=lambda t: t.start()).span() if trouves else None


def lire(texte: str, langue: str | None) -> tuple[str, str | None]:
    """Rend la date en AAAA-MM-JJ, et une raison si une personne doit la confirmer."""
    simple = simplifier(texte)
    lu = next((t for forme in _FORMES if (t := forme.fullmatch(simple))), None)
    if lu is None:
        raise ValeurRefusee("Date attendue, par exemple 24/12/2026")
    groupes = lu.groupdict()
    annee = int(groupes["a"])
    raison = None
    if annee < 100:
        annee += 2000
        raison = "L'année est écrite sur deux chiffres"
    if "x" in groupes:
        jour, mois = int(groupes["x"]), int(groupes["y"])
        if langue == MOIS_JOUR:
            jour, mois = mois, jour
        elif langue != "fr" and jour <= 12 and mois <= 12 and jour != mois:
            # 03/04/2026 est le 3 avril en France et le 4 mars aux États-Unis.
            raison = "Date ambiguë : le jour et le mois peuvent être inversés"
        elif langue == "en" and mois > 12:
            jour, mois = mois, jour
    else:
        jour = int(groupes["j"])
        mois = _MOIS[groupes["nom"]] if groupes.get("nom") else int(groupes["m"])
    try:
        return date(annee, mois, jour).isoformat(), raison
    except ValueError:
        raise ValeurRefusee("Cette date n'existe pas") from None
