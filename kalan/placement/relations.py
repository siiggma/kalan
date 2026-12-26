"""Place des champs les uns par rapport aux autres (champ de Markov, propagation de croyance).

Chaque champ dit aux autres où il s'attend à les voir. Ces avis sont échangés plusieurs fois : une
place seule très probable, mais loin de tous les autres champs, perd contre une place cohérente.
"""

from collections.abc import Mapping, Sequence
from typing import Any

import numpy as np

from kalan.placement.feuille import Place

_TOURS = 5
_AMORTI = 0.5
_ECART = 0.02
"""En largeurs de page. À cette distance de la place attendue, l'accord commence à baisser."""
_POIDS = 1.5
_ECART_MAXIMAL = 6.0
_MEME_PLACE = 8.0

_Tableau = np.ndarray[Any, np.dtype[Any]]


def accorder(
    possibles: Mapping[str, Sequence[tuple[Place, float]]],
    montrees: Sequence[Mapping[str, Place]],
) -> dict[str, list[float]]:
    """L'avis final sur chaque place possible, 0 pour la meilleure de son champ."""
    cles = [c for c, places in possibles.items() if places]
    seuls = {c: _borner(np.array([note for _, note in possibles[c]])) for c in cles}
    cadres = {c: _cadres([p for p, _ in possibles[c]]) for c in cles}
    liens: dict[tuple[str, str], _Tableau] = {}
    for rang, a in enumerate(cles):
        for b in cles[rang + 1 :]:
            ensemble = [(e[a], e[b]) for e in montrees if a in e and b in e]
            if ensemble:
                lien = _lier(cadres[a], cadres[b], ensemble)
                lien -= _MEME_PLACE * _communs(possibles[a], possibles[b])
                liens[a, b], liens[b, a] = lien, lien.T
    avis = {(a, b): np.zeros(len(possibles[b])) for a, b in liens}
    for _ in range(_TOURS):
        sommes = {c: seuls[c] + sum(m for (_, b), m in avis.items() if b == c) for c in cles}
        nouveaux = {}
        for (a, b), lien in liens.items():
            message = ((sommes[a] - avis[b, a])[:, None] + lien).max(0)
            message -= message.max()
            nouveaux[a, b] = _AMORTI * avis[a, b] + (1 - _AMORTI) * message
        avis = nouveaux
    rendus = {}
    for c in cles:
        total = seuls[c] + sum(m for (_, b), m in avis.items() if b == c)
        rendus[c] = (total - total.max()).tolist()
    return rendus


def _borner(notes: _Tableau) -> _Tableau:
    hautes: _Tableau = np.maximum(notes - notes.max(), -_ECART_MAXIMAL)
    return hautes


def _cadres(places: Sequence[Place]) -> _Tableau:
    return np.array([(p.x0, p.x1, p.y, p.page) for p in places], dtype=float)


def _lier(a: _Tableau, b: _Tableau, ensemble: Sequence[tuple[Place, Place]]) -> _Tableau:
    """Accord de chaque paire de places avec l'exemple qui lui ressemble le plus."""
    ecarts = b[None] - a[:, None]
    accords = []
    for x, y in ensemble:
        voulu = _cadres([y])[0] - _cadres([x])[0]
        # Une valeur plus longue ne garde qu'un de ses deux bords.
        de_cote = np.abs(ecarts[..., :2] - voulu[:2]).min(-1)
        de_haut = np.abs(ecarts[..., 2] - voulu[2])
        autre_page = ecarts[..., 3] != voulu[3]
        distance = np.hypot(de_cote, de_haut) / _ECART
        accords.append(-np.log1p(distance**2) - 2 * autre_page)
    meilleurs: _Tableau = _POIDS * np.max(accords, axis=0)
    return meilleurs


def _communs(a: Sequence[tuple[Place, float]], b: Sequence[tuple[Place, float]]) -> _Tableau:
    return np.array([[bool(set(x.mots) & set(y.mots)) for y, _ in b] for x, _ in a], dtype=float)
