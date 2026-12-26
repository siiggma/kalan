"""Ce qui est dessiné sur une page sans être du texte : codes-barres et traits."""

import logging
from typing import Any, Literal

import cv2
import numpy as np

from kalan.modeles import CodeBarres, Position, Trait
from kalan.ocr import Image

_technique = logging.getLogger(__name__)
_FONCE = 140
_LONGUEUR = 0.04
"""En part du plus grand côté. Un trait plus court est souvent une lettre."""
_EPAISSEUR = 0.004
_TRAITS_MAX = 200
_CODES_MAX = 50
_TEXTE_MAX = 2000


def codes(image: Image, numero: int) -> list[CodeBarres]:
    """Vide si la bibliothèque n'est pas installée : cette lecture est facultative."""
    try:
        import zxingcpp
    except ImportError:
        _technique.warning("zxing-cpp n'est pas installé : les codes-barres ne sont pas lus")
        return []
    hauteur, largeur = image.shape[:2]
    trouves = list[CodeBarres]()
    for lu in zxingcpp.read_barcodes(image)[:_CODES_MAX]:
        if not lu.valid or not lu.text.strip():
            continue
        p = lu.position
        x, y = zip(*((c.x, c.y) for c in _coins(p)), strict=True)
        matrice = bool(lu.format in _matrices(zxingcpp))
        trouves.append(
            CodeBarres(
                id=f"p{numero}c{len(trouves) + 1}",
                texte=lu.text.strip()[:_TEXTE_MAX],
                sorte=str(lu.format).rpartition(".")[2],
                matrice=matrice,
                vertical=not matrice and abs(abs(lu.rotation) - 90) < 45,
                position=_position(min(x), min(y), max(x), max(y), largeur, hauteur),
            )
        )
    return trouves


def _coins(p: Any) -> tuple[Any, ...]:
    return p.top_left, p.top_right, p.bottom_right, p.bottom_left


def _matrices(zxing: Any) -> list[Any]:
    f = zxing.BarcodeFormat
    return list(zxing.barcode_formats_list(f.AllMatrix))


def traits(image: Image) -> list[Trait]:
    gris = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    fonce = cv2.threshold(gris, _FONCE, 255, cv2.THRESH_BINARY_INV)[1]
    hauteur, largeur = fonce.shape
    longueur = max(20, round(_LONGUEUR * max(fonce.shape)))
    epaisseur = max(3, round(_EPAISSEUR * max(fonce.shape)))
    sens: tuple[Literal["horizontal", "vertical"], ...] = ("horizontal", "vertical")
    trouves: list[tuple[int, Trait]] = []
    for nom in sens:
        couche = nom == "horizontal"
        noyau = np.ones((1, longueur) if couche else (longueur, 1), dtype=np.uint8)
        # Seul ce qui est long et droit reste après cette ouverture.
        reste = cv2.morphologyEx(fonce, cv2.MORPH_OPEN, noyau)
        for x, y, large, haut, _ in cv2.connectedComponentsWithStats(reste)[2][1:].tolist():
            if (haut if couche else large) <= epaisseur:
                place = _position(x, y, x + large, y + haut, largeur, hauteur)
                trouves.append((max(large, haut), Trait(sens=nom, position=place)))
    # Un tableau a beaucoup de traits : les plus longs disent le plus.
    trouves.sort(key=lambda t: -t[0])
    return sorted((t for _, t in trouves[:_TRAITS_MAX]), key=lambda t: t.position[1])


def _position(x0: float, y0: float, x1: float, y1: float, largeur: int, hauteur: int) -> Position:
    def part(valeur: float, cote: int) -> float:
        return round(min(1.0, max(0.0, valeur / cote)), 5)

    return part(x0, largeur), part(y0, hauteur), part(x1, largeur), part(y1, hauteur)
