"""Coupe une page en morceaux assez courts pour le modèle."""

from collections.abc import Sequence
from dataclasses import dataclass, field

import numpy as np
from numpy.typing import NDArray

from kalan.appris.donnees import Carte, cadre
from kalan.modeles import Page

_RECOUVREMENT = 64
"""Signes partagés entre deux morceaux, pour ne pas couper une valeur en deux."""
_BORDS = ([0, 0, 0, 0], [1000, 1000, 1000, 1000])


@dataclass
class Morceau:
    page: int
    signes: list[int]
    cadres: list[list[int]]
    mots: dict[int, int] = field(default_factory=dict)
    """Rang du mot dans la page, et place de son premier signe dans le morceau."""


def decouper(page: Page, signes: Sequence[Sequence[int]], carte: Carte) -> list[Morceau]:
    """`signes` donne ceux de chaque mot de la page."""
    place = carte.longueur - 2
    morceaux, debut = [], 0
    while debut < len(signes):
        fin, total = debut, 0
        while fin < len(signes) and total + len(signes[fin]) <= place:
            total += len(signes[fin])
            fin += 1
        fin = max(fin, debut + 1)
        morceaux.append(_assembler(page, signes, debut, fin, carte))
        if fin >= len(signes):
            break
        recul, partages = fin, 0
        while recul - 1 > debut and partages < min(_RECOUVREMENT, place // 4):
            recul -= 1
            partages += len(signes[recul])
        debut = recul
    return morceaux


def _assembler(
    page: Page, signes: Sequence[Sequence[int]], debut: int, fin: int, carte: Carte
) -> Morceau:
    morceau = Morceau(page.numero, [carte.debut], [_BORDS[0]])
    for rang in range(debut, fin):
        # Un mot plus long qu'un morceau entier n'a pas de sens : sa fin est coupée.
        siens = list(signes[rang])[: carte.longueur - 2]
        if not siens:
            continue
        morceau.mots[rang] = len(morceau.signes)
        morceau.signes += siens
        morceau.cadres += [cadre(page.mots[rang])] * len(siens)
    morceau.signes.append(carte.fin)
    morceau.cadres.append(_BORDS[1])
    return morceau


def entrees(morceaux: Sequence[Morceau], carte: Carte) -> dict[str, NDArray[np.int64]]:
    largeur = max(len(m.signes) for m in morceaux)
    signes = np.full((len(morceaux), largeur), carte.vide, np.int64)
    cadres = np.zeros((len(morceaux), largeur, 4), np.int64)
    masque = np.zeros((len(morceaux), largeur), np.int64)
    for i, morceau in enumerate(morceaux):
        n = len(morceau.signes)
        signes[i, :n], cadres[i, :n], masque[i, :n] = morceau.signes, morceau.cadres, 1
    return {"signes": signes, "cadres": cadres, "masque": masque}
