"""Kalan, moteur de lecture de documents de Colibri Document."""

from importlib import metadata
from typing import TYPE_CHECKING, Any

from kalan.erreurs import CodeErreur, ErreurKalan
from kalan.modeles import Document

if TYPE_CHECKING:
    from kalan.moteur import Kalan

__all__ = ["CodeErreur", "Document", "ErreurKalan", "Kalan", "__version__"]

try:
    __version__ = metadata.version("kalan")
except metadata.PackageNotFoundError:
    # Dossier du code ajouté au chemin de Python, sans installation.
    __version__ = "0"


def __getattr__(nom: str) -> Any:
    # Les modèles et OpenCV ne sont chargés que pour lire, pas pour contrôler une valeur.
    if nom == "Kalan":
        from kalan.moteur import Kalan

        return Kalan
    raise AttributeError(nom)
