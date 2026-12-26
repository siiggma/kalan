"""Algorithme hongrois : donne une place à chaque champ, pour le meilleur total.

Une même place ne sert ainsi jamais deux fois.
"""

from collections.abc import Sequence


def affecter(couts: Sequence[Sequence[float]]) -> list[int]:
    """Colonne donnée à chaque ligne. Il faut au moins autant de colonnes que de lignes."""
    if not couts:
        return []
    lignes, colonnes = len(couts), len(couts[0])
    if colonnes < lignes:
        raise ValueError("Il faut au moins une colonne par ligne")
    infini = float("inf")
    prix_ligne, prix_colonne = [0.0] * (lignes + 1), [0.0] * (colonnes + 1)
    prise, chemin = [0] * (colonnes + 1), [0] * (colonnes + 1)
    for ligne in range(1, lignes + 1):
        prise[0], ici = ligne, 0
        reste, vue = [infini] * (colonnes + 1), [False] * (colonnes + 1)
        while prise[ici]:
            vue[ici] = True
            actuelle, ecart, suivante = prise[ici], infini, 0
            for c in range(1, colonnes + 1):
                if vue[c]:
                    continue
                cout = couts[actuelle - 1][c - 1] - prix_ligne[actuelle] - prix_colonne[c]
                if cout < reste[c]:
                    reste[c], chemin[c] = cout, ici
                if reste[c] < ecart:
                    ecart, suivante = reste[c], c
            for c in range(colonnes + 1):
                if vue[c]:
                    prix_ligne[prise[c]] += ecart
                    prix_colonne[c] -= ecart
                else:
                    reste[c] -= ecart
            ici = suivante
        while ici:
            prise[ici], ici = prise[chemin[ici]], chemin[ici]
    donnees = [0] * lignes
    for c in range(1, colonnes + 1):
        if prise[c]:
            donnees[prise[c] - 1] = c - 1
    return donnees
