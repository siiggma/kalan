"""Extraction des champs d'un document."""

from collections.abc import Sequence
from typing import Protocol

from kalan.modeles import Champ, Page
from kalan.types import TypeAttendu


class Extracteur(Protocol):
    nom: str

    def extraire(self, pages: Sequence[Page], attendu: TypeAttendu) -> list[Champ]:
        """Rend tous les champs attendus. Un champ non trouvé est vide, avec une raison."""
        ...
