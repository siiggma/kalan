"""Suite de signes attendue pour une valeur (chaîne de Markov).

Chaque signe est jugé d'après celui qui le précède, dans les valeurs montrées par une personne.
"""

import math
from collections import Counter
from collections.abc import Iterable, Sequence
from itertools import pairwise

_BORD = "\n"
_CLASSES = 6
"""Chiffre, majuscule, minuscule, ponctuation, espace, bord."""
_SIGNES = 60
_LISSAGE = 0.3
"""Un signe jamais vu reste possible."""


class Chaine:
    def __init__(self, valeurs: Iterable[str]) -> None:
        self._exacts, self._classes = Counter[str](), Counter[str]()
        self._departs, self._departs_classes = Counter[str](), Counter[str]()
        for valeur in valeurs:
            for avant, signe in _paires(valeur):
                a, b = _classe(avant), _classe(signe)
                self._exacts[avant + signe] += 1
                self._departs[avant] += 1
                self._classes[a + b] += 1
                self._departs_classes[a] += 1

    def noter(self, valeur: str) -> float:
        """Logarithme moyen de la probabilité de chaque signe : 0 au mieux."""
        paires = _paires(valeur)
        return sum(math.log(self._probable(a, b)) for a, b in paires) / len(paires)

    def _probable(self, avant: str, signe: str) -> float:
        exact = (self._exacts[avant + signe] + _LISSAGE / _SIGNES) / (
            self._departs[avant] + _LISSAGE
        )
        a, b = _classe(avant), _classe(signe)
        classe = (self._classes[a + b] + _LISSAGE / _CLASSES) / (
            self._departs_classes[a] + _LISSAGE
        )
        return (exact + classe) / 2


def _paires(valeur: str) -> Sequence[tuple[str, str]]:
    signes = _BORD + valeur.strip(" :") + _BORD
    return list(pairwise(signes))


def _classe(signe: str) -> str:
    if signe.isdigit():
        return "9"
    if signe.isalpha():
        return "A" if signe.isupper() else "a"
    return signe if signe in (" ", _BORD) else "."
