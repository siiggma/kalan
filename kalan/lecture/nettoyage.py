"""Prépare une image pour l'OCR : sens, inclinaison, ombre, netteté, page vide."""

from dataclasses import dataclass

import cv2
import numpy as np

from kalan.ocr import Image, MoteurOcr, Quadrilateres

_COTE_REPERAGE = 1280
_ANGLE_MINIMUM = 0.3
_ECART_FOND = 25
_ENCRE_MINIMUM = 0.0002
# Valeur de départ, à régler avec de vrais scans.
SEUIL_NETTETE = 60.0


@dataclass(frozen=True)
class ImagePrete:
    image: Image
    rotation: float
    nettete: float


def est_vide(image: Image) -> bool:
    """Une page vide n'a presque aucun point nettement plus sombre que le papier."""
    gris = _reduire(_en_gris(image), 1000)
    # Le bord d'un scan est souvent sombre : il ne compte pas.
    marge_y, marge_x = gris.shape[0] // 33, gris.shape[1] // 33
    centre = gris[marge_y : gris.shape[0] - marge_y, marge_x : gris.shape[1] - marge_x]
    if centre.size == 0:
        return False
    fond = cv2.medianBlur(centre, 51) if min(centre.shape) > 51 else np.median(centre)
    encre = fond.astype(np.int16) - centre.astype(np.int16) > 40
    return bool(encre.mean() < _ENCRE_MINIMUM)


def preparer(image: Image, ocr: MoteurOcr) -> ImagePrete:
    propre = corriger_ombre(image)
    droite, rotation = _redresser(propre, ocr)
    return ImagePrete(droite, rotation, mesurer_nettete(droite))


def mesurer_nettete(image: Image) -> float:
    """Force des contours là où il y a de l'encre : bas pour un scan flou."""
    gris = _en_gris(image)
    contours = np.abs(cv2.Laplacian(gris, cv2.CV_32F))
    return float(np.percentile(contours, 99))


def corriger_ombre(image: Image) -> Image:
    """Égalise le papier quand il est inégal ou gris ; laisse un bon scan intact."""
    gris = _en_gris(image)
    petit = _reduire(gris, 400)
    papier = cv2.medianBlur(cv2.dilate(petit, np.ones((9, 9), np.uint8)), 31)
    clair, sombre = np.percentile(papier, [95, 5])
    if clair - sombre < _ECART_FOND and clair > 200:
        return image
    fond = cv2.resize(papier, (gris.shape[1], gris.shape[0]), interpolation=cv2.INTER_LINEAR)
    corrige = cv2.divide(gris, np.maximum(fond, 1), scale=255)
    return np.asarray(cv2.cvtColor(corrige, cv2.COLOR_GRAY2BGR), dtype=np.uint8)


def _redresser(image: Image, ocr: MoteurOcr) -> tuple[Image, float]:
    petit = _reduire(image, _COTE_REPERAGE)
    zones = ocr.zones(petit)
    if len(zones) == 0:
        return image, 0.0
    quarts = 0
    if _lignes_verticales(zones):
        quarts = 1
        petit = np.ascontiguousarray(np.rot90(petit, -1))
        zones = ocr.zones(petit)
    if len(zones) and ocr.a_l_envers(petit, zones):
        quarts += 2
    angle = _inclinaison(zones) if len(zones) else 0.0
    droite = np.ascontiguousarray(np.rot90(image, -quarts)) if quarts else image
    if abs(angle) >= _ANGLE_MINIMUM:
        droite = _tourner(droite, angle)
    else:
        angle = 0.0
    rotation = quarts * 90 - angle
    return droite, round(rotation - 360 if rotation > 180 else rotation, 2)


def _cotes(zones: Quadrilateres) -> tuple[np.ndarray, np.ndarray]:
    horizontal = zones[:, 1] - zones[:, 0]
    vertical = zones[:, 3] - zones[:, 0]
    return horizontal, vertical


def _lignes_verticales(zones: Quadrilateres) -> bool:
    horizontal, vertical = _cotes(zones)
    largeurs, hauteurs = np.linalg.norm(horizontal, axis=1), np.linalg.norm(vertical, axis=1)
    longues = np.maximum(largeurs, hauteurs)
    return bool(longues[hauteurs > 1.5 * largeurs].sum() > longues.sum() / 2)


def _inclinaison(zones: Quadrilateres) -> float:
    """Angle des lignes en degrés, positif quand elles descendent vers la droite."""
    horizontal, vertical = _cotes(zones)
    largeurs, hauteurs = np.linalg.norm(horizontal, axis=1), np.linalg.norm(vertical, axis=1)
    longues = largeurs > 10 * hauteurs
    if not longues.any():
        # Sur une ligne courte, un seul pixel fausse l'angle : il en faut plusieurs.
        longues = largeurs > 3 * hauteurs
        if longues.sum() < 5:
            return 0.0
    angles = np.degrees(np.arctan2(horizontal[longues, 1], horizontal[longues, 0]))
    ordre = np.argsort(angles)
    cumul = np.cumsum(largeurs[longues][ordre])
    return float(angles[ordre][np.searchsorted(cumul, cumul[-1] / 2)])


def _tourner(image: Image, angle: float) -> Image:
    """Tourne sans rien couper : la page est agrandie, avec un fond blanc."""
    hauteur, largeur = image.shape[:2]
    matrice = cv2.getRotationMatrix2D((largeur / 2, hauteur / 2), angle, 1.0)
    cos, sin = abs(matrice[0, 0]), abs(matrice[0, 1])
    nouvelle_l = round(hauteur * sin + largeur * cos)
    nouvelle_h = round(hauteur * cos + largeur * sin)
    matrice[0, 2] += (nouvelle_l - largeur) / 2
    matrice[1, 2] += (nouvelle_h - hauteur) / 2
    tournee = cv2.warpAffine(
        image,
        matrice,
        (nouvelle_l, nouvelle_h),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_CONSTANT,
        borderValue=(255, 255, 255),
    )
    return np.asarray(tournee, dtype=np.uint8)


def _en_gris(image: Image) -> Image:
    return np.asarray(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY), dtype=np.uint8)


def _reduire(image: Image, cote: int) -> Image:
    facteur = cote / max(image.shape[:2])
    if facteur >= 1:
        return image
    return np.asarray(
        cv2.resize(image, None, fx=facteur, fy=facteur, interpolation=cv2.INTER_AREA),
        dtype=np.uint8,
    )
