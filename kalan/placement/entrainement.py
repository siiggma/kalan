"""Apprend l'empilement. Demande scikit-learn, qui n'est pas installé chez le client."""

from collections.abc import Hashable, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.isotonic import IsotonicRegression

from kalan.placement.notes import NOMS
from kalan.placement.pile import Pile

_PARTS = 3


@dataclass(frozen=True)
class Ligne:
    """Une place possible, dont la bonne réponse est connue."""

    cas: Hashable
    """Le même pour toutes les places d'un champ dans un document."""
    source: str
    """Fournisseur du document lu."""
    exemples: frozenset[str]
    """Fournisseurs des exemples."""
    notes: tuple[float, ...]
    juste: bool


def apprendre(lignes: Sequence[Ligne], origine: str) -> Pile:
    notes = np.array([x.notes for x in lignes], dtype=np.float32)
    justes = np.array([x.juste for x in lignes])
    arbres = _modele().fit(notes, justes)
    courbe = _calibrer(lignes, notes, justes)
    return Pile(
        origine=origine,
        notes=list(NOMS),
        depart=round(float(arbres._baseline_prediction.item()), 6),
        arbres=[_noeuds(p[0].nodes) for p in arbres._predictors],
        brutes=[round(float(x), 6) for x in courbe.X_thresholds_],
        justes=[round(float(x), 6) for x in courbe.y_thresholds_],
    )


def _modele() -> Any:
    return HistGradientBoostingClassifier(
        max_iter=120,
        learning_rate=0.08,
        max_leaf_nodes=15,
        min_samples_leaf=60,
        l2_regularization=1.0,
        early_stopping=False,
        random_state=0,
    )


def _calibrer(lignes: Sequence[Ligne], notes: Any, justes: Any) -> Any:
    """Chaque fournisseur est noté par un modèle qui ne l'a jamais vu, même en exemple."""
    sources = sorted({x.source for x in lignes})
    meilleures: dict[Hashable, tuple[float, bool]] = {}
    for part in range(_PARTS):
        gardees = set(sources[part::_PARTS])
        mesure = np.array([x.source in gardees for x in lignes])
        appris = ~mesure & np.array([not gardees & x.exemples for x in lignes])
        modele = _modele().fit(notes[appris], justes[appris])
        probables = modele.predict_proba(notes[mesure])[:, 1]
        for rang, note in zip(np.flatnonzero(mesure).tolist(), probables, strict=True):
            cas = lignes[rang].cas
            if cas not in meilleures or note > meilleures[cas][0]:
                meilleures[cas] = float(note), lignes[rang].juste
    # Seule la réponse retenue compte : c'est elle que la personne verra.
    retenues = np.array(list(meilleures.values()), dtype=float)
    return IsotonicRegression(out_of_bounds="clip").fit(retenues[:, 0], retenues[:, 1])


def _noeuds(arbre: Any) -> list[list[float]]:
    return [
        [-1, 0, 0, 0, round(float(n["value"]), 7)]
        if n["is_leaf"]
        else [int(n["feature_idx"]), float(n["num_threshold"]), int(n["left"]), int(n["right"]), 0]
        for n in arbre
    ]
