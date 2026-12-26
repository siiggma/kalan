"""Interface commune des moteurs d'OCR : chacun peut être remplacé."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

from kalan.modeles import Vertical

Image = NDArray[np.uint8]
"""Image en couleur, canaux bleu, vert, rouge."""
Boite = tuple[float, float, float, float]
"""Gauche, haut, droite, bas."""
Quadrilateres = NDArray[np.float64]
"""Une zone de texte par ligne : quatre points (x, y), depuis le coin haut gauche."""


@dataclass(frozen=True)
class MotLu:
    texte: str
    boite: Boite
    """Gauche, haut, droite, bas, en pixels."""
    score: float
    vertical: Vertical | None = None


class MoteurOcr(Protocol):
    nom: str

    def zones(self, image: Image) -> Quadrilateres:
        """Repère les lignes de texte sans les lire."""
        ...

    def a_l_envers(self, image: Image, zones: Quadrilateres) -> bool:
        """Dit si la majorité des lignes est tournée de 180 degrés."""
        ...

    def lire(self, image: Image) -> list[MotLu]:
        """Lit les mots, dans l'ordre des lignes."""
        ...


def recouvre(position: Boite, deja: Sequence[Boite]) -> bool:
    """Vrai si un tiers du mot est sous un mot déjà lu."""
    g, h, d, b = position
    surface = (d - g) * (b - h)
    return surface <= 0 or any(
        max(0.0, min(d, x1) - max(g, x0)) * max(0.0, min(b, y1) - max(h, y0)) > surface / 3
        for x0, y0, x1, y1 in deja
    )
