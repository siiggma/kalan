"""Reconnaît le français et l'anglais grâce à leurs mots les plus courants."""

from collections.abc import Iterable

_MOTS_COURANTS = {
    "fr": frozenset(
        "le la les un une des du de et est à au aux en dans pour par sur avec ce cette "
        "qui que ne pas nous vous il elle son sa ses où".split()
    ),
    "en": frozenset(
        "the a an of and is are to in for by on with this that which not we you he she "
        "his her its be has have from".split()
    ),
}


def reconnaitre(mots: Iterable[str], langues: Iterable[str]) -> str | None:
    """Renvoie la langue dominante, ou rien si le texte ne permet pas de trancher."""
    propres = [mot.strip(".,;:!?()«»\"'").lower() for mot in mots]
    totaux = sorted(
        ((sum(m in _MOTS_COURANTS[langue] for m in propres), langue) for langue in langues),
        reverse=True,
    )
    if not totaux or totaux[0][0] < 2:
        return None
    if len(totaux) > 1 and totaux[0][0] == totaux[1][0]:
        return None
    return totaux[0][1]
