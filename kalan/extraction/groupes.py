"""Groupe : plusieurs éléments cherchés ensemble, car ils sont imprimés les uns près des autres."""

import math
from collections.abc import Sequence
from dataclasses import dataclass

from kalan.extraction.recherche import reperer
from kalan.extraction.reperes import boite
from kalan.modeles import Mot, Page, Position
from kalan.texte import Ligne
from kalan.types import Element, ParGroupe

_MM = 25.4 / 72


@dataclass(frozen=True)
class Trouve:
    ligne: Ligne
    debut: int
    fin: int
    langue: str | None
    place: Position

    @property
    def mots(self) -> list[Mot]:
        return self.ligne.mots(self.debut, self.fin)


def elements(contenu: Sequence[Ligne], voulu: Element, motif_montant: str) -> list[Trouve]:
    trouves = []
    for ligne in contenu:
        for debut, fin, langue in reperer(ligne, voulu, motif_montant):
            if mots := ligne.mots(debut, fin):
                trouves.append(Trouve(ligne, debut, fin, langue, boite(mots)))
    return trouves


def chercher(
    page: Page, contenu: Sequence[Ligne], voulu: ParGroupe, motif_montant: str
) -> list[Trouve]:
    """L'élément qui donne la valeur, pour chaque groupe complet de la page."""
    listes = [elements(contenu, e, motif_montant) for e in voulu.elements]
    gardes: list[Trouve] = []
    for premier in listes[0]:
        groupe = [premier]
        for possibles in listes[1:]:
            proches = [
                (distance, t)
                for t in possibles
                if (distance := _distance(page, premier.place, t.place)) <= voulu.distance
                and not any(_memes(t, deja) for deja in groupe)
            ]
            if not proches:
                break
            groupe.append(min(proches, key=lambda x: x[0])[1])
        if len(groupe) == len(listes):
            gardee = groupe[voulu.garde - 1]
            if not any(_memes(gardee, g) for g in gardes):
                gardes.append(gardee)
    return gardes


def _memes(a: Trouve, b: Trouve) -> bool:
    return bool({m.id for m in a.mots} & {m.id for m in b.mots})


def _distance(page: Page, a: Position, b: Position) -> float:
    """En millimètres, d'un bord à l'autre."""
    x = max(0.0, a[0] - b[2], b[0] - a[2]) * page.largeur
    y = max(0.0, a[1] - b[3], b[1] - a[3]) * page.hauteur
    return math.hypot(x, y) * _MM
