"""Lecture des champs écrits à la main. Elle est lente : elle se fait après l'imprimé."""

from dataclasses import dataclass
from typing import TYPE_CHECKING, Protocol

if TYPE_CHECKING:
    # Une application qui contrôle seulement des valeurs n'a pas besoin de NumPy.
    from kalan.ocr import Image

A_LIRE = "Champ écrit à la main, pas encore lu"
ILLISIBLE = "L'écriture n'a pas pu être lue"


@dataclass(frozen=True)
class Ecrit:
    texte: str
    score: float
    complet: bool = True
    """Faux si le modèle a été arrêté avant la fin : son texte ne vaut rien."""


class LectureIndisponible(Exception):
    """Le modèle ne répond pas. Le document n'est pas en cause : on peut réessayer."""


class LecteurManuscrit(Protocol):
    nom: str

    def lire(self, image: "Image") -> Ecrit:
        """Lit une petite zone de page."""
        ...
