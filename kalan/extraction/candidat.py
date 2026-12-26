"""Une valeur possible pour un champ, avant que la meilleure soit retenue."""

from collections.abc import Sequence
from dataclasses import dataclass

from kalan.modeles import Mot, Page
from kalan.texte import Ligne

DOUTE = 0.5
"""Score d'une valeur qu'une personne doit confirmer."""

Lues = Sequence[tuple[Page, Sequence[Ligne]]]
"""Chaque page, avec ses lignes."""


@dataclass(frozen=True)
class Candidat:
    texte: str
    valeur: str | None
    mots: Sequence[Mot]
    score: float
    rang: int
    raison: str | None = None
    libelle: Sequence[Mot] = ()
    exact: bool = True
    page: int = 0
    note: float = 1.0
    """Accord avec les repères réglés, de 0 à 1."""
    eloignement: float = 0.0
    """Jusqu'au repère le plus proche, en millimètres."""
    recherche: int = 0
    """0 pour les libellés du champ, puis le rang de la recherche."""
