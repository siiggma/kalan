"""Paragraphes : des lignes qui se suivent dans la même colonne."""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field

from kalan.extraction.reperes import boite
from kalan.modeles import Mot, Page, Position
from kalan.texte import contient, lignes, simplifier
from kalan.types import ParParagraphe

_INTERLIGNE = 1.1
"""En hauteurs de ligne. Un blanc plus grand commence un autre paragraphe."""
_BORD = 0.012
"""En largeurs de page. Deux bords plus proches sont alignés."""


@dataclass
class _Bloc:
    lignes: list[list[Mot]] = field(default_factory=list)

    @property
    def place(self) -> Position:
        return boite([m for ligne in self.lignes for m in ligne])


def paragraphes(page: Page) -> list[list[list[Mot]]]:
    """Mots de chaque ligne, pour chaque paragraphe."""
    blocs: list[_Bloc] = []
    for ligne in lignes(page):
        debut = 0
        for part in ligne.texte.split("\t"):
            mots = ligne.mots(debut, debut + len(part))
            debut += len(part) + 1
            if mots:
                _placer(blocs, mots)
    return [b.lignes for b in blocs]


def _placer(blocs: list[_Bloc], mots: list[Mot]) -> None:
    ici = boite(mots)
    hauteur = ici[3] - ici[1]
    for bloc in reversed(blocs):
        avant, place = boite(bloc.lignes[-1]), bloc.place
        ecart = ici[1] - avant[3]
        memes = min(hauteur, avant[3] - avant[1]) > 0.6 * max(hauteur, avant[3] - avant[1])
        chevauche = ici[0] < place[2] and ici[2] > place[0]
        if memes and chevauche and -0.5 * hauteur < ecart <= _INTERLIGNE * hauteur:
            bloc.lignes.append(mots)
            return
    blocs.append(_Bloc([mots]))


def chercher(page: Page, voulu: ParParagraphe) -> Iterator[list[Mot]]:
    for bloc in paragraphes(page):
        if not voulu.mini <= len(bloc) <= voulu.maxi:
            continue
        if voulu.alignement != "tous" and not _aligne(bloc, voulu.alignement):
            continue
        texte = simplifier(" ".join(m.texte for ligne in bloc for m in ligne))
        if not voulu.contient or contient(texte, simplifier(voulu.contient)):
            yield [m for ligne in bloc for m in ligne]


def _aligne(bloc: Sequence[Sequence[Mot]], sens: str) -> bool:
    cadres = [boite(ligne) for ligne in bloc]
    bords = [{"gauche": c[0], "droite": c[2], "centre": (c[0] + c[2]) / 2}[sens] for c in cadres]
    return max(bords) - min(bords) <= _BORD
