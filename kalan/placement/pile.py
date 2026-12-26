"""Empilement : réunit toutes les notes d'une place en une probabilité d'être juste.

Le modèle est une suite de petits arbres (gradient boosting), puis une courbe qui ramène leur
réponse à une vraie proportion (régression isotonique). Il est livré dans `pile.json`, sans aucun
texte de document. `entrainement` sait le refaire avec d'autres documents.
"""

import json
from collections.abc import Sequence
from functools import cached_property, lru_cache
from pathlib import Path
from typing import Any

import numpy as np
from pydantic import BaseModel, ConfigDict

from kalan.placement.notes import NOMS

FICHIER = Path(__file__).with_name("pile.json")
_PLANCHER, _PLAFOND = 0.001, 0.999
"""Jamais une certitude absolue."""

_Tableau = np.ndarray[Any, np.dtype[Any]]


class Pile(BaseModel):
    model_config = ConfigDict(extra="forbid")

    version_format: int = 1
    origine: str
    """Documents d'apprentissage, sans donnée de client."""
    notes: list[str]
    depart: float
    arbres: list[list[list[float]]]
    """Un nœud : note, seuil, suivant si plus petit ou égal, suivant sinon, valeur. Une feuille a
    la note -1."""
    brutes: list[float]
    justes: list[float]
    """Courbe : une probabilité brute donne une proportion juste."""

    @cached_property
    def _noeuds(self) -> _Tableau:
        taille = max(len(a) for a in self.arbres)
        vide = [[-1.0, 0.0, 0.0, 0.0, 0.0]]
        return np.array([a + vide * (taille - len(a)) for a in self.arbres])

    def noter(self, notes: Sequence[Sequence[float]]) -> tuple[list[float], list[float]]:
        """Pour chaque place : la note qui sert à comparer, puis la probabilité d'être juste."""
        if not notes:
            return [], []
        lues = np.asarray(notes, dtype=np.float32)
        noeuds, arbres = self._noeuds, np.arange(len(self.arbres))[None]
        lignes = np.arange(len(lues))[:, None]
        ici = np.zeros((len(lues), len(self.arbres)), dtype=int)
        while True:
            quoi = noeuds[arbres, ici, 0].astype(int)
            if (quoi < 0).all():
                break
            petit = lues[lignes, quoi] <= noeuds[arbres, ici, 1]
            suivant = np.where(petit, noeuds[arbres, ici, 2], noeuds[arbres, ici, 3]).astype(int)
            ici = np.where(quoi < 0, ici, suivant)
        brutes = self.depart + noeuds[arbres, ici, 4].sum(1)
        probables = np.interp(1 / (1 + np.exp(-brutes)), self.brutes, self.justes)
        return brutes.tolist(), np.clip(probables, _PLANCHER, _PLAFOND).tolist()


@lru_cache(maxsize=1)
def livree() -> Pile:
    pile = Pile.model_validate(json.loads(FICHIER.read_text(encoding="utf-8")))
    if tuple(pile.notes) != NOMS:
        raise ValueError("Le modèle d'empilement ne correspond pas à cette version de Kalan")
    return pile
