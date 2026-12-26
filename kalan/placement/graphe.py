"""Compare les voisins de deux textes : à gauche, à droite, au-dessus et en dessous.

Deux textes se ressemblent s'ils sont proches, et si leurs voisins se ressemblent aussi. Ce calcul
est refait plusieurs fois : la ressemblance passe ainsi de voisin en voisin.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np

from kalan.placement.feuille import Feuille, dessin
from kalan.texte import ressemblance

_TOURS = 8
_PROPRE = 0.4
"""Part du texte lui-même. Le reste vient de ses quatre voisins."""
_SANS_VOISIN = 0.6
_LOIN = 9.0

_Tableau = np.ndarray[Any, np.dtype[Any]]


@dataclass(frozen=True)
class Graphe:
    voisins: _Tableau
    """Rang du voisin dans chaque direction. Le dernier rang, en plus, veut dire « aucun »."""
    textes: list[str]
    dessins: list[str]
    nombres: _Tableau


def tracer(feuille: Feuille) -> Graphe:
    morceaux = feuille.morceaux
    n = len(morceaux)
    x0, x1, y0, y1, page = (
        np.array([getattr(m, nom) for m in morceaux]) for nom in ("x0", "x1", "y0", "y1", "page")
    )
    y, hauteur = (y0 + y1) / 2, y1 - y0
    meme_page = page[:, None] == page[None]
    np.fill_diagonal(meme_page, False)
    commun_y = np.minimum(y1[:, None], y1[None]) - np.maximum(y0[:, None], y0[None])
    commun_x = np.minimum(x1[:, None], x1[None]) - np.maximum(x0[:, None], x0[None])
    ligne = meme_page & (commun_y > 0.3 * np.minimum(hauteur[:, None], hauteur[None]))
    colonne = meme_page & ~ligne & (commun_x > 0)
    a_droite, dessous = x0[None] - x1[:, None], y[None] - y[:, None]
    directions = (
        (ligne & (a_droite.T > -0.005), a_droite.T),
        (ligne & (a_droite > -0.005), a_droite),
        (colonne & (dessous < 0), -dessous),
        (colonne & (dessous > 0), dessous),
    )
    voisins = np.full((4, n), n)
    for rang, (permis, distance) in enumerate(directions):
        distances = np.where(permis, distance, _LOIN)
        voisins[rang] = np.where(distances.min(1) < _LOIN, distances.argmin(1), n)
    return Graphe(
        voisins,
        [m.compact for m in morceaux],
        [dessin(m.texte) for m in morceaux],
        np.array(
            [sum(c.isdigit() for c in m.compact) > 0.3 * max(1, len(m.compact)) for m in morceaux]
        ),
    )


def ressemblances(a: Graphe, b: Graphe) -> _Tableau:
    """Une ligne par texte de `a`, une colonne par texte de `b`."""
    textes = _comparer(a.textes, b.textes) ** 2
    dessins = _comparer(a.dessins, b.dessins) * 0.8
    deux_nombres = a.nombres[:, None] & b.nombres[None]
    un_nombre = a.nombres[:, None] ^ b.nombres[None]
    depart = np.where(deux_nombres, dessins, np.where(un_nombre, 0, np.maximum(textes, 0.15)))
    notes = depart
    for _ in range(_TOURS):
        bordees = np.zeros((notes.shape[0] + 1, notes.shape[1] + 1))
        bordees[:-1, :-1] = notes
        bordees[-1, -1] = _SANS_VOISIN
        voisins = sum(bordees[a.voisins[d][:, None], b.voisins[d][None]] for d in range(4))
        notes = _PROPRE * depart + (1 - _PROPRE) * voisins / 4
    return notes


def _comparer(a: Sequence[str], b: Sequence[str]) -> _Tableau:
    connus = {(x, y): ressemblance(x, y) for x in set(a) for y in set(b)}
    return np.array([[connus[x, y] for y in b] for x in a], dtype=np.float64)
