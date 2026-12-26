"""Ce qui est dessiné sur une page sans être du texte : codes-barres et traits."""

import logging
from collections.abc import Sequence
from typing import Any, Literal

import cv2
import numpy as np

from kalan.modeles import Case, CodeBarres, Mot, Position, Trait
from kalan.ocr import Image

_technique = logging.getLogger(__name__)
_FONCE = 190
"""Les filets d'un tableau sont souvent gris clair."""
_LONGUEUR = 0.04
"""En part du plus grand côté. Un trait plus court est souvent une lettre."""
_EPAISSEUR = 0.004
_TRAITS_MAX = 200
_CODES_MAX = 50
_TEXTE_MAX = 2000
_HAUTEUR_A4 = 2339
"""Pixels à 200 points par pouce. Les tailles ci-dessous sont données pour cette hauteur."""
_CASE = (18, 64)
"""Côté d'une case, de 2,3 à 8 mm, bords compris."""
_CARREE = 1.33
_BORD_PLEIN = 0.75
_COCHEE, _VIDE = 0.1, 0.04
"""Part d'encre à l'intérieur. Entre les deux, une personne décide."""
_CASES_MAX = 300
_ENCRE = (8, 5)
"""Largeur et hauteur minimales d'un dessin, en pixels."""
_ENCRES_MAX = 100
_MOT_SUR = 0.8
"""En dessous, un « mot » peut être une signature que l'OCR a essayé de lire."""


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


def cases(image: Image) -> list[Case]:
    """Carrés vides ou cochés. Une lettre comme « D » est collée à la suivante, pas une case."""
    encre, echelle = _encre(image)
    hauteur, largeur = encre.shape
    droits = _droits(encre, round(15 * echelle))
    mini, maxi = (cote * echelle for cote in _CASE)
    trouvees: list[tuple[float, float, Case]] = []
    contours = cv2.findContours(droits, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)[0]
    for x, y, large, haut in sorted(tuple(map(int, cv2.boundingRect(c))) for c in contours):
        if not (mini <= large <= maxi and mini <= haut <= maxi):
            continue
        cx, cy = x + large / 2, y + haut / 2
        deja = any(abs(cx - a) < mini / 2 and abs(cy - b) < mini / 2 for a, b, _ in trouvees)
        if deja or max(large / haut, haut / large) > _CARREE:
            continue
        if not _quatre_bords(droits[y : y + haut, x : x + large]):
            continue
        libre = encre[y + haut * 2 // 5 : y + haut * 3 // 4, x + large + 2 :][:, : large // 5]
        if libre.any():
            continue
        bord = max(3, round(6 * echelle), large // 5)
        part = float((encre[y + bord : y + haut - bord, x + bord : x + large - bord] > 0).mean())
        cochee = True if part >= _COCHEE else False if part <= _VIDE else None
        place = _position(x, y, x + large, y + haut, largeur, hauteur)
        trouvees.append((cx, cy, Case(cochee=cochee, position=place)))
    return sorted((c for *_, c in trouvees[:_CASES_MAX]), key=lambda c: c.position[1])


def _encre(image: Image) -> tuple[Image, float]:
    """Ce qui est plus foncé que le papier autour, même dans une ombre."""
    gris = cv2.GaussianBlur(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), (3, 3), 0)
    echelle = max(gris.shape) / _HAUTEUR_A4
    voisinage = max(3, round(41 * echelle)) | 1
    moyenne, inverse = cv2.ADAPTIVE_THRESH_MEAN_C, cv2.THRESH_BINARY_INV
    encre = cv2.adaptiveThreshold(gris, 255, moyenne, inverse, voisinage, 15)
    return np.asarray(encre, dtype=np.uint8), echelle


def _droits(encre: Image, longueur: int) -> Image:
    longueur = max(5, longueur)
    couches = [
        cv2.morphologyEx(encre, cv2.MORPH_OPEN, np.ones(forme, np.uint8))
        for forme in ((1, longueur), (longueur, 1))
    ]
    reunis = cv2.bitwise_or(*couches)
    fermes = cv2.morphologyEx(reunis, cv2.MORPH_CLOSE, np.ones((3, 3), np.uint8))
    return np.asarray(fermes, dtype=np.uint8)


def _quatre_bords(carre: Image) -> bool:
    plein, bord = carre > 0, max(2, carre.shape[1] // 6)
    bords = (
        plein[:bord].any(axis=0),
        plein[-bord:].any(axis=0),
        plein[:, :bord].any(axis=1),
        plein[:, -bord:].any(axis=1),
    )
    return min(float(b.mean()) for b in bords) >= _BORD_PLEIN


def encres(image: Image, mots: Sequence[Mot], cases: Sequence[Case]) -> list[Position]:
    """Dessins qui restent une fois retirés le texte imprimé, les traits et les cases."""
    encre, echelle = _encre(image)
    hauteur, largeur = encre.shape
    droits = _droits(encre, round(60 * echelle))
    encre = encre & ~np.asarray(cv2.dilate(droits, np.ones((3, 3), np.uint8)), dtype=np.uint8)
    marge = round(3 * echelle)
    imprimes = [m.position for m in mots if m.score is None or m.score >= _MOT_SUR]
    for gauche, haut, droite, bas in (*imprimes, *(c.position for c in cases)):
        x0, y0 = (max(0, int(v) - marge) for v in (gauche * largeur, haut * hauteur))
        encre[y0 : round(bas * hauteur) + marge, x0 : round(droite * largeur) + marge] = 0
    cote = max(3, round(24 * echelle))
    # Les traits de stylo d'une même signature ne se touchent pas toujours.
    blocs = cv2.morphologyEx(encre, cv2.MORPH_CLOSE, np.ones((cote, cote), np.uint8))
    places = cv2.connectedComponentsWithStats(blocs)[2][1:].tolist()
    mini = [round(c * echelle) for c in _ENCRE]
    grands = [p for p in places if p[2] >= mini[0] and p[3] >= mini[1]]
    grands.sort(key=lambda p: -p[2] * p[3])
    return [
        _position(x, y, x + large, y + haut, largeur, hauteur)
        for x, y, large, haut, _ in grands[:_ENCRES_MAX]
    ]


def _position(x0: float, y0: float, x1: float, y1: float, largeur: int, hauteur: int) -> Position:
    def part(valeur: float, cote: int) -> float:
        return round(min(1.0, max(0.0, valeur / cote)), 5)

    return part(x0, largeur), part(y0, hauteur), part(x1, largeur), part(y1, hauteur)
