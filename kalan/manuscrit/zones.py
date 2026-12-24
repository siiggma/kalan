"""Trouve où une personne a écrit : à droite du libellé imprimé, ou juste en dessous.

PP-OCRv6 donne la place des libellés. Rien ne cherche encore du manuscrit dans toute la page.
"""

from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import cv2
import numpy as np

from kalan.extraction.regles import Libelle, chercher_libelles
from kalan.modeles import Page, Position
from kalan.ocr import Image
from kalan.texte import Ligne, lignes
from kalan.types import ChampAttendu

_BORD = 0.985
_ENCRE = 40
_ENCRE_MINIMUM = 0.004
"""Part de la zone couverte d'encre. En dessous, c'est une poussière."""


@dataclass(frozen=True)
class Zone:
    page: int
    position: Position


def possibles(page: Page, champs: Sequence[ChampAttendu]) -> dict[str, list[Zone]]:
    """Zones à regarder pour chaque champ manuscrit, de la plus sûre à la moins sûre."""
    contenu = lignes(page)
    libelles = list(chercher_libelles(contenu, champs))
    boites = [_boite(contenu, x) for x in libelles]
    voulus = {c.cle for c in champs if c.manuscrit}
    trouvees: dict[str, list[tuple[int, Zone]]] = {}
    for libelle, boite in zip(libelles, boites, strict=True):
        if libelle.champ in voulus:
            autres = [b for b in boites if b != boite]
            trouvees.setdefault(libelle.champ, []).extend(
                (libelle.rang, Zone(page.numero, p)) for p in _autour(boite, autres)
            )
    return {
        cle: [zone for _, zone in sorted(zones, key=lambda x: x[0])]
        for cle, zones in trouvees.items()
    }


def _boite(contenu: Sequence[Ligne], libelle: Libelle) -> Position:
    mots = contenu[libelle.ligne].mots(libelle.debut, libelle.fin)
    gauches, hauts, droites, bas = zip(*(m.position for m in mots), strict=True)
    return min(gauches), min(hauts), max(droites), max(bas)


def _autour(boite: Position, autres: Sequence[Position]) -> Iterator[Position]:
    """L'écriture déborde de la ligne, mais ne passe pas sur un autre libellé."""
    g, h, d, b = boite
    hauteur = b - h
    fin = min((x[0] for x in autres if x[0] >= d and x[1] < b and x[3] > h), default=_BORD)
    haut = max((x[3] for x in autres if x[3] <= h and _croise(x, d, fin)), default=0.0)
    bas = min((x[1] for x in autres if x[1] >= b and _croise(x, d, fin)), default=1.0)
    yield d, max(haut, h - 0.8 * hauteur), fin, min(bas, b + 0.6 * hauteur)
    bas = min((x[1] for x in autres if x[1] >= b and _croise(x, g, fin)), default=1.0)
    yield max(0.0, g - 0.01), b, fin, min(bas, b + 3 * hauteur)


def _croise(boite: Position, gauche: float, droite: float) -> bool:
    return boite[0] < droite and boite[2] > gauche


def encre(image: Image, zone: Position) -> tuple[Position, Image] | None:
    """Serre la zone autour de l'écriture. Rien si elle est vide."""
    haut_page, large_page = image.shape[:2]
    g, d = int(zone[0] * large_page), int(zone[2] * large_page)
    h, b = int(zone[1] * haut_page), int(zone[3] * haut_page)
    coupe = image[h:b, g:d]
    if min(coupe.shape[:2]) < 8:
        return None
    traces = _traces(coupe)
    if traces.mean() < _ENCRE_MINIMUM:
        return None
    lignes_, colonnes = np.nonzero(traces)
    marge = max(4, coupe.shape[0] // 8)
    haut, bas = max(0, int(lignes_.min()) - marge), int(lignes_.max()) + marge
    gauche, droite = max(0, int(colonnes.min()) - marge), int(colonnes.max()) + marge
    serre = coupe[haut:bas, gauche:droite]
    position = (
        round((g + gauche) / large_page, 5),
        round((h + haut) / haut_page, 5),
        round(min(d, g + droite) / large_page, 5),
        round(min(b, h + bas) / haut_page, 5),
    )
    return position, np.ascontiguousarray(serre)


def _traces(coupe: Image) -> np.ndarray:
    """Points d'encre, sans les lignes à remplir ni les points de suite."""
    gris = cv2.cvtColor(coupe, cv2.COLOR_BGR2GRAY).astype(np.int16)
    noirs = (np.median(gris) - gris > _ENCRE).astype(np.uint8)
    long = max(20, coupe.shape[1] // 6)
    trait = cv2.getStructuringElement(cv2.MORPH_RECT, (long, 1))
    # Les points d'une ligne pointillée sont d'abord réunis.
    reunis = cv2.morphologyEx(noirs, cv2.MORPH_CLOSE, np.ones((1, 7), np.uint8))
    regles = cv2.dilate(cv2.morphologyEx(reunis, cv2.MORPH_OPEN, trait), np.ones((3, 1), np.uint8))
    reste = cv2.bitwise_and(noirs, cv2.bitwise_not(regles * 255))
    # Un point isolé n'est pas de l'écriture.
    nombre, _, mesures, _ = cv2.connectedComponentsWithStats(reste, connectivity=8)
    etiquettes = cv2.connectedComponents(reste, connectivity=8)[1]
    gardes = [i for i in range(1, nombre) if mesures[i, cv2.CC_STAT_HEIGHT] >= coupe.shape[0] / 10]
    return np.isin(etiquettes, gardes)
