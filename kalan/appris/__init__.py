"""Modèles entraînés sur les documents du client. Les règles restent toujours là.

Un modèle est un dossier : `carte.json`, `modele.onnx` et `mots.json`. Il tourne sur CPU, sans
PyTorch.
"""

from pathlib import Path
from typing import Protocol

from kalan.classement import Classeur
from kalan.extraction import Extracteur

DESACCORD = "Les règles et le modèle ne sont pas d'accord"


class ModeleIllisible(Exception):
    """Le dossier du modèle est absent, incomplet ou d'un autre format."""


class ModeleAppris(Protocol):
    nom: str

    def classeur(self) -> Classeur: ...

    def extracteur(self) -> Extracteur: ...


def charger(dossier: Path, fils: int = 0) -> ModeleAppris:
    from kalan.appris.modele import ModeleOnnx

    return ModeleOnnx(dossier, fils)
