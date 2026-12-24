"""Kalan, moteur de lecture de documents de Colibri Document."""

from typing import TYPE_CHECKING, Any

from kalan.erreurs import CodeErreur, ErreurKalan
from kalan.modeles import Document

if TYPE_CHECKING:
    from kalan.moteur import Kalan

__all__ = ["CodeErreur", "Document", "ErreurKalan", "Kalan"]


def __getattr__(nom: str) -> Any:
    # Les modèles et OpenCV ne sont chargés que pour lire, pas pour contrôler une valeur.
    if nom == "Kalan":
        from kalan.moteur import Kalan

        return Kalan
    raise AttributeError(nom)
