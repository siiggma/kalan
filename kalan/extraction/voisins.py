"""Propose les repères d'une valeur montrée par une personne, avec leur distance."""

from collections import Counter
from collections.abc import Sequence, Set
from dataclasses import dataclass, replace

from kalan.extraction.memoire import Exemple
from kalan.extraction.reperes import Cote4, boite, ecart, trouver
from kalan.extraction.zone import dedans
from kalan.modeles import Mot, Page, Position
from kalan.placement.feuille import Feuille
from kalan.texte import simplifier
from kalan.types import Ancre, Repere

_COTES: tuple[Cote4, ...] = (
    "droite",
    "dessous",
    "gauche",
    "dessus",
)
_TOLERANCE = 5.0
_LOIN = 120.0
"""En millimètres. Un texte plus loin ne dit presque rien de la valeur."""


@dataclass(frozen=True)
class Voisin:
    repere: Repere
    mots: list[str]
    """Sur la page du premier exemple."""
    page: int
    exemples: int
    """Exemples où il est imprimé."""
    conseille: bool = False
    """Le plus utile des quatre."""


def proposer_reperes(cle: str, exemples: Sequence[Exemple]) -> list[Voisin]:
    """Le texte imprimé le plus proche de chaque côté, présent dans tous les exemples.

    Le premier exemple est la page que la personne regarde. Une distance qui change d'un exemple
    à l'autre agrandit la tolérance.
    """
    montrees = [m for e in exemples if (m := _montree(cle, e))]
    if not montrees:
        return []
    page, valeur = montrees[0]
    imprimes = _imprimes(page, {m.id for m in valeur})
    voisins = []
    for cote in _COTES:
        proches = []
        for texte, mots in imprimes:
            distance = ecart(page, mots, valeur, cote)
            if distance is not None and distance <= _LOIN:
                proches.append((distance, texte, mots))
        for _, texte, mots in sorted(proches, key=lambda x: x[:2]):
            distances = [_distance(texte, cote, *m) for m in montrees]
            justes = [d for d in distances if d is not None]
            if len(justes) < len(montrees):
                continue
            voisins.append(
                Voisin(_regler(texte, cote, justes), [m.id for m in mots], page.numero, len(justes))
            )
            break
    if voisins:
        rang = max(range(len(voisins)), key=lambda i: _utilite(page, voisins[i], valeur))
        voisins[rang] = replace(voisins[rang], conseille=True)
    return voisins


def _regler(texte: str, cote: Cote4, distances: Sequence[float]) -> Repere:
    texte = texte[:200]
    if cote in ("droite", "gauche"):
        # Un montant est calé à droite : sa distance au libellé change avec sa longueur.
        return Repere(texte=texte, cote=cote)
    return Repere(
        texte=texte,
        cote=cote,
        distance=round((min(distances) + max(distances)) / 2, 1),
        tolerance=min(200, round(max(_TOLERANCE, max(distances) - min(distances)), 1)),
    )


def _utilite(page: Page, voisin: Voisin, valeur: Sequence[Mot]) -> tuple[bool, bool, float]:
    """Même ligne d'abord, puis même colonne, puis le plus proche."""
    if voisin.repere.distance is None:
        return True, voisin.repere.cote == "droite", 0
    ici, la = boite(_mots(page, voisin.mots)), boite(valeur)
    return False, ici[0] < la[2] and ici[2] > la[0], -voisin.repere.distance


def _imprimes(page: Page, pris: Set[str]) -> list[tuple[str, list[Mot]]]:
    """Textes qui restent d'un document à l'autre, et imprimés une seule fois sur la page.

    « Total HT : 100,00 » donne « Total HT » : la valeur change, le libellé reste.
    """
    par_id = {m.id: m for m in page.mots}
    trouves = []
    for morceau in Feuille([page]).morceaux:
        debut: list[Mot] = []
        for mot in (par_id[id_] for id_ in morceau.mots):
            if mot.id in pris or any(c.isdigit() for c in mot.texte):
                break
            debut.append(mot)
            if mot.texte.endswith(":"):
                break
        texte = " ".join(m.texte for m in debut).strip(" :.–—-_*")
        if sum(c.isalpha() for c in texte) >= 3:
            trouves.append((texte[:200], debut))
    nombres = Counter(simplifier(texte) for texte, _ in trouves)
    return [(texte, mots) for texte, mots in trouves if nombres[simplifier(texte)] == 1]


def _montree(cle: str, exemple: Exemple) -> tuple[Page, list[Mot]] | None:
    voulus = exemple.places.get(cle, ())
    for page in exemple.pages:
        if mots := _mots(page, voulus):
            return page, mots
    return None


def _mots(page: Page, voulus: Sequence[str]) -> list[Mot]:
    return [m for m in page.mots if m.id in voulus]


def _distance(
    texte: str,
    cote: Cote4,
    page: Page,
    valeur: Sequence[Mot],
) -> float | None:
    distances = [d for m in trouver(page, texte) if (d := ecart(page, m, valeur, cote)) is not None]
    return min(distances, default=None)


def regler_repere(page: Page, repere: Sequence[str], valeur: Sequence[str]) -> Repere | None:
    """Repère que la personne montre elle-même. Sa place et sa distance sont mesurées."""
    ici, la = _mots(page, repere), _mots(page, valeur)
    texte = " ".join(m.texte for m in ici).strip(" :")[:200]
    if not texte:
        return None
    if la:
        for cote in _COTES:
            if (distance := ecart(page, ici, la, cote)) is not None:
                return _regler(texte, cote, [distance])
    return Repere(texte=texte)


def proposer_ancres(page: Page, zone: Position, autres: Sequence[Sequence[Page]]) -> list[Ancre]:
    """Textes que la zone peut suivre, le plus sûr en premier : même ligne, puis le plus proche.

    `autres` : pages des autres exemples. Un texte absent de l'un d'eux n'est pas un repère.
    """
    cadre = [Mot(id="", texte="", position=zone, score=None)]
    notes = []
    for texte, mots in _imprimes(page, {m.id for m in page.mots if dedans(m, zone)}):
        if not all(any(trouver(p, texte) for p in pages) for pages in autres):
            continue
        distances = [(c, d) for c in _COTES if (d := ecart(page, mots, cadre, c)) is not None]
        for cote, distance in distances[:1]:
            place = boite(mots)
            colonne = place[0] < zone[2] and place[2] > zone[0]
            rang = 0 if cote == "droite" else 1 if colonne else 2
            notes.append((rang, distance, Ancre(texte=texte, position=place)))
    notes.sort(key=lambda x: x[:2])
    return [ancre for _, _, ancre in notes[:6]]
