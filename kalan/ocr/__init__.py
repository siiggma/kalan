"""Interface commune des moteurs d'OCR : chacun peut être remplacé."""

from dataclasses import dataclass
from typing import Protocol

import numpy as np
from numpy.typing import NDArray

Image = NDArray[np.uint8]
"""Image en couleur, canaux bleu, vert, rouge."""
Quadrilateres = NDArray[np.float64]
"""Une zone de texte par ligne : quatre points (x, y), depuis le coin haut gauche."""


@dataclass(frozen=True)
class MotLu:
    texte: str
    boite: tuple[float, float, float, float]
    """Gauche, haut, droite, bas, en pixels."""
    score: float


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
