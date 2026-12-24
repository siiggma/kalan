"""Lit une image, avec toutes ses pages si c'est un TIFF."""

import warnings
from collections.abc import Generator
from pathlib import Path

import numpy as np
from PIL import Image as Pil
from PIL import ImageOps, UnidentifiedImageError

from kalan.erreurs import CodeErreur, ErreurKalan
from kalan.lecture.formats import Limites
from kalan.lecture.pdf import RESOLUTION, PageSource
from kalan.ocr import Image

_FORMATS = ("PNG", "JPEG", "TIFF", "BMP", "WEBP")


def ouvrir(chemin: Path, limites: Limites) -> Generator[PageSource]:
    try:
        with warnings.catch_warnings():
            # La taille est contrôlée ci-dessous, avec la limite de Kalan.
            warnings.simplefilter("ignore", Pil.DecompressionBombWarning)
            image = Pil.open(chemin, formats=_FORMATS)
    except Pil.DecompressionBombError as erreur:
        raise ErreurKalan(CodeErreur.FICHIER_TROP_GRAND, "Image trop grande") from erreur
    except (UnidentifiedImageError, OSError) as erreur:
        raise ErreurKalan(CodeErreur.FICHIER_ENDOMMAGE, "Image illisible") from erreur
    with image:
        total = getattr(image, "n_frames", 1)
        if total > limites.pages:
            raise ErreurKalan(
                CodeErreur.FICHIER_TROP_GRAND, f"{total} pages, pour une limite de {limites.pages}"
            )
        for index in range(total):
            yield _lire_page(image, index, limites, seule=total == 1)


def _lire_page(image: Pil.Image, index: int, limites: Limites, seule: bool) -> PageSource:
    try:
        image.seek(index)
        if image.width * image.height > limites.pixels:
            raise ErreurKalan(CodeErreur.FICHIER_TROP_GRAND, "Image trop grande")
        droite = ImageOps.exif_transpose(image)
        points = _en_points(image, droite.size)
        return PageSource(index + 1, *points, image=_en_tableau(droite))
    except (OSError, SyntaxError, ValueError, EOFError) as erreur:
        if seule:
            raise ErreurKalan(CodeErreur.FICHIER_ENDOMMAGE, "Image illisible") from erreur
        return PageSource(index + 1, 0.0, 0.0, erreur="Page abîmée dans l'image")


def _en_tableau(image: Pil.Image) -> Image:
    if image.mode.startswith("I;16"):
        # Pillow coupe les niveaux au-delà de 255 au lieu de les réduire.
        image = Pil.fromarray((np.asarray(image) >> 8).astype(np.uint8))
    if "A" in image.getbands() or "transparency" in image.info:
        calque = image.convert("RGBA")
        fond = Pil.new("RGBA", calque.size, "white")
        image = Pil.alpha_composite(fond, calque)
    return np.ascontiguousarray(np.asarray(image.convert("RGB"))[:, :, ::-1])


def _en_points(image: Pil.Image, taille: tuple[int, int]) -> tuple[float, float]:
    declaree = image.info.get("dpi", (0, 0))[0]
    # Beaucoup d'images annoncent 72 ou 96 sans que ce soit vrai pour un scan.
    resolution = float(declaree) if 100 <= float(declaree) <= 1200 else RESOLUTION
    return taille[0] * 72 / resolution, taille[1] * 72 / resolution
