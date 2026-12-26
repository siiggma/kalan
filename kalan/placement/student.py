"""Distance apprise entre chaque repère et la valeur, puis note de chaque place possible.

Avec peu d'exemples, l'écart habituel part d'une valeur prudente, qui grandit avec la distance
(estimation bayésienne). La note suit une loi de Student : un repère déplacé pèse peu.
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass
from statistics import median

from kalan.placement.feuille import Feuille, Place, Possible

_REPERES_MAX = 8
_LIBERTE = 3
_PRUDENCE = 2
"""Poids de l'écart de départ, en nombre d'exemples."""


@dataclass(frozen=True)
class Montre:
    """Un exemple où une personne a montré la valeur du champ."""

    feuille: Feuille
    place: Place


@dataclass(frozen=True)
class Repere:
    """Un texte présent dans tous les exemples, et la place de la valeur par rapport à lui."""

    texte: str
    imprime: str
    dx0: float
    dx1: float
    dy: float
    ecart_x: float
    ecart_y: float

    @property
    def distance(self) -> float:
        return math.hypot(min(abs(self.dx0), abs(self.dx1)), self.dy)

    @property
    def flou(self) -> float:
        """Petit pour un repère sûr : proche de la valeur, et toujours à la même distance."""
        return self.ecart_x * self.ecart_y * (1 + 4 * self.distance)


def apprendre(exemples: Sequence[Montre]) -> list[Repere]:
    if not exemples:
        return []
    premier = exemples[0]
    montree = premier.place
    trouves = []
    for texte, places in premier.feuille.reperes.items():
        ici = [p for p in places if p.page == montree.page]
        if len(ici) != 1 or texte == montree.compact or _porte(ici[0], montree):
            continue
        ecarts = _ecarts(texte, exemples)
        if ecarts:
            trouves.append(_mesurer(texte, ici[0].texte, ecarts))
    return sorted(trouves, key=lambda r: r.flou)


def _porte(repere: Place, valeur: Place) -> bool:
    return (
        repere.x0 <= valeur.x0 + 1e-6
        and repere.x1 >= valeur.x1 - 1e-6
        and abs(repere.y - valeur.y) < 0.004
    )


def _ecarts(texte: str, exemples: Sequence[Montre]) -> list[tuple[float, float, float]]:
    """Vide si un exemple n'a pas ce repère, ou s'il l'a deux fois."""
    ecarts = []
    for e in exemples:
        la = [p for p, _ in e.feuille.retrouver(texte) if p.page == e.place.page]
        if len(la) != 1:
            return []
        ecarts.append((e.place.x0 - la[0].x0, e.place.x1 - la[0].x0, e.place.y - la[0].y))
    return ecarts


def _mesurer(texte: str, imprime: str, ecarts: Sequence[tuple[float, float, float]]) -> Repere:
    dx0, dx1, dy = (median(valeurs) for valeurs in zip(*ecarts, strict=True))
    distance = math.hypot(min(abs(dx0), abs(dx1)), dy)
    poids = _PRUDENCE + len(ecarts) - 1
    # Une valeur est calée à gauche ou à droite : le bord le plus stable compte.
    vu_x = min(sum((e[0] - dx0) ** 2 for e in ecarts), sum((e[1] - dx1) ** 2 for e in ecarts))
    vu_y = sum((e[2] - dy) ** 2 for e in ecarts)
    depart_x, depart_y = 0.006 + 0.02 * distance, 0.004 + 0.06 * abs(dy)
    return Repere(
        texte,
        imprime,
        dx0,
        dx1,
        dy,
        math.sqrt((_PRUDENCE * depart_x**2 + vu_x) / poids),
        math.sqrt((_PRUDENCE * depart_y**2 + vu_y) / poids),
    )


def noter(
    feuille: Feuille, reperes: Sequence[Repere], places: Sequence[Possible]
) -> dict[tuple[str, ...], float]:
    """Logarithme de la vraisemblance de chaque place. Vide si aucun repère n'est imprimé."""
    presents = []
    for repere in reperes:
        if la := feuille.retrouver(repere.texte):
            presents.append((repere, la))
        if len(presents) == _REPERES_MAX:
            break
    if not presents:
        return {}
    poids = [1 / (1 + 0.35 * rang) for rang in range(len(presents))]
    return {
        p.place.mots: sum(
            w * max(_accord(p.place, repere, ici, note) for ici, note in la)
            for w, (repere, la) in zip(poids, presents, strict=True)
        )
        / sum(poids)
        for p in places
    }


def _accord(valeur: Place, repere: Repere, ici: Place, ressemblance: float) -> float:
    if ici.page != valeur.page:
        return -9.0
    x = min(abs(valeur.x0 - ici.x0 - repere.dx0), abs(valeur.x1 - ici.x0 - repere.dx1))
    x, y = x / repere.ecart_x, (valeur.y - ici.y - repere.dy) / repere.ecart_y
    loi = -(_LIBERTE + 2) / 2 * math.log(1 + (x**2 + y**2) / _LIBERTE)
    return max(-9.0, loi + 2 * math.log(ressemblance))
