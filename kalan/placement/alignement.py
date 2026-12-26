"""Aligne deux documents, texte par texte, dans l'ordre de lecture (Needleman-Wunsch).

Une ligne ajoutée ou retirée ne décale pas la suite : elle devient un trou dans l'alignement.
"""

from typing import Any

import numpy as np

from kalan.placement.feuille import Feuille, dessin

_IDENTIQUES = 2.0
_MEME_DESSIN = 1.0
_AUTRES = -1.0
_TROU = 0.4

_Tableau = np.ndarray[Any, np.dtype[Any]]


def positions(modele: Feuille, feuille: Feuille) -> _Tableau:
    """Pour chaque texte de `modele`, son rang de lecture attendu dans `feuille`."""
    a, b = modele.ordre_de_lecture, feuille.ordre_de_lecture
    trouves = _aligner(_comparer(modele, a, feuille, b))
    connus = [i for i, j in enumerate(trouves) if j >= 0]
    if not connus:
        return np.full(len(a), np.nan)
    # Un texte sans partenaire est attendu entre ses deux voisins alignés.
    attendus = np.interp(range(len(a)), connus, [trouves[i] for i in connus])
    rendus = np.empty(len(a))
    rendus[a] = attendus
    return rendus


def _comparer(modele: Feuille, a: list[int], feuille: Feuille, b: list[int]) -> _Tableau:
    def lire(vue: Feuille, ordre: list[int]) -> tuple[_Tableau, _Tableau]:
        ici = [vue.morceaux[i] for i in ordre]
        return np.array([m.compact for m in ici]), np.array([dessin(m.texte) for m in ici])

    (textes_a, dessins_a), (textes_b, dessins_b) = lire(modele, a), lire(feuille, b)
    chiffres = np.char.find(dessins_a, "9") >= 0
    memes = (dessins_a[:, None] == dessins_b[None]) & chiffres[:, None]
    notes = np.where(memes, _MEME_DESSIN, _AUTRES)
    return np.where(textes_a[:, None] == textes_b[None], _IDENTIQUES, notes)


def _aligner(notes: _Tableau) -> list[int]:
    n, m = notes.shape
    couts = _TROU * np.arange(m + 1)
    sommes = np.zeros((n + 1, m + 1))
    sommes[0] = -couts
    for i in range(1, n + 1):
        ligne = sommes[i - 1] - _TROU
        ligne[1:] = np.maximum(ligne[1:], sommes[i - 1, :-1] + notes[i - 1])
        # Un trou de n'importe quelle longueur, sans boucle sur les colonnes.
        sommes[i] = np.maximum.accumulate(ligne + couts) - couts
    trouves, i, j = [-1] * n, n, m
    while i and j:
        if np.isclose(sommes[i, j], sommes[i - 1, j - 1] + notes[i - 1, j - 1]):
            i, j = i - 1, j - 1
            trouves[i] = j if notes[i, j] > 0 else -1
        elif np.isclose(sommes[i, j], sommes[i - 1, j] - _TROU):
            i -= 1
        else:
            j -= 1
    return trouves
