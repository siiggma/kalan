"""Lit un PDF page par page : texte déjà présent, sinon image pour l'OCR."""

import ctypes
from collections.abc import Generator
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pypdfium2 as pdfium
import pypdfium2.raw as brut

from kalan.erreurs import CodeErreur, ErreurKalan
from kalan.lecture.formats import Limites
from kalan.ocr import Image

RESOLUTION = 200
_REPERE = 100_000
_IMAGE_DOMINANTE = 0.5
_TEXTE_COURT = 100


@dataclass(frozen=True)
class MotTexte:
    texte: str
    position: tuple[float, float, float, float]


@dataclass(frozen=True)
class PageSource:
    """Une page prête à lire. Quand `mots` est rempli, `image` sert seulement à la montrer."""

    numero: int
    largeur: float
    hauteur: float
    mots: list[MotTexte] | None = None
    image: Image | None = None
    texte_invisible: bool = False
    erreur: str | None = None


def ouvrir(chemin: Path, limites: Limites, montrer: bool = False) -> Generator[PageSource]:
    """`montrer` : dessiner aussi les pages dont le texte est déjà dans le fichier."""
    try:
        # Les octets sont chargés : sous Windows, le fichier d'origine reste ainsi libre.
        pdf = pdfium.PdfDocument(chemin.read_bytes())
    except pdfium.PdfiumError as erreur:
        if brut.FPDF_GetLastError() == brut.FPDF_ERR_PASSWORD or "password" in str(erreur).lower():
            raise ErreurKalan(CodeErreur.FICHIER_PROTEGE, "PDF avec mot de passe") from erreur
        raise ErreurKalan(CodeErreur.FICHIER_ENDOMMAGE, "PDF illisible") from erreur
    with closing(pdf):
        if len(pdf) == 0:
            raise ErreurKalan(CodeErreur.FICHIER_ENDOMMAGE, "PDF sans page")
        if len(pdf) > limites.pages:
            raise ErreurKalan(
                CodeErreur.FICHIER_TROP_GRAND,
                f"{len(pdf)} pages, pour une limite de {limites.pages}",
            )
        for index in range(len(pdf)):
            yield _lire_page(pdf, index, limites, montrer)


def _lire_page(pdf: Any, index: int, limites: Limites, montrer: bool) -> PageSource:
    numero = index + 1
    try:
        with closing(pdf[index]) as page:
            largeur, hauteur = page.get_size()
            mots = _mots(page)
            if _texte_suffisant(page, mots):
                image = _image(page, limites) if montrer else None
                return PageSource(numero, largeur, hauteur, mots, image, _invisible(page))
            return PageSource(numero, largeur, hauteur, image=_image(page, limites))
    except pdfium.PdfiumError:
        return PageSource(numero, 0.0, 0.0, erreur="Page abîmée dans le PDF")


def _image(page: Any, limites: Limites) -> Image:
    largeur, hauteur = page.get_size()
    echelle = RESOLUTION / 72
    pixels = largeur * hauteur * echelle**2
    if pixels > limites.pixels:
        echelle *= (limites.pixels / pixels) ** 0.5
    rendu = page.render(scale=echelle, rev_byteorder=False)
    try:
        tableau = rendu.to_numpy()
        if tableau.ndim == 2:
            tableau = tableau[:, :, None]
        if tableau.shape[2] == 1:
            tableau = np.repeat(tableau, 3, axis=2)
        return np.ascontiguousarray(tableau[:, :, :3]).copy()
    finally:
        rendu.close()


def _mots(page: Any) -> list[MotTexte]:
    """Regroupe les caractères en mots, avec leur place sur la page affichée."""
    mots: list[MotTexte] = []
    lettres: list[str] = []
    boites: list[tuple[float, float, float, float]] = []
    taille = page.get_size()

    def fermer() -> None:
        if lettres and boites:
            bords = np.array(boites)
            position = (*bords[:, :2].min(axis=0), *bords[:, 2:].max(axis=0))
            g, h, d, b = (min(1.0, max(0.0, float(v))) for v in position)
            if d > g and b > h:
                mots.append(MotTexte("".join(lettres), (g, h, d, b)))
        lettres.clear()
        boites.clear()

    with closing(page.get_textpage()) as texte:
        # Certains caractères occupent deux unités : on lit donc un code par caractère.
        for i in range(texte.count_chars()):
            code = brut.FPDFText_GetUnicode(texte, i)
            caractere = chr(code) if 0 < code < 0x110000 else ""
            if not caractere or caractere.isspace() or code < 32:
                fermer()
                continue
            boite = _boite(page, texte, i)
            if boites and boite and _separes(boites[-1], boite, taille):
                fermer()
            lettres.append(caractere)
            if boite:
                boites.append(boite)
        fermer()
    return mots


def _boite(page: Any, texte: Any, i: int) -> tuple[float, float, float, float] | None:
    g, d, b, h = (ctypes.c_double() for _ in range(4))
    if not brut.FPDFText_GetCharBox(texte, i, g, d, b, h):
        return None
    x0, y0 = _sur_la_page(page, g.value, h.value)
    x1, y1 = _sur_la_page(page, d.value, b.value)
    return min(x0, x1), min(y0, y1), max(x0, x1), max(y0, y1)


def _sur_la_page(page: Any, x: float, y: float) -> tuple[float, float]:
    """Tient compte de la rotation et du cadrage inscrits dans le PDF."""
    px, py = ctypes.c_int(), ctypes.c_int()
    brut.FPDF_PageToDevice(page, 0, 0, _REPERE, _REPERE, 0, x, y, px, py)
    return px.value / _REPERE, py.value / _REPERE


def _separes(
    avant: tuple[float, float, float, float],
    apres: tuple[float, float, float, float],
    taille: tuple[float, float],
) -> bool:
    """Deux lettres éloignées sont dans deux mots, même sans espace dans le fichier."""
    ecart_x = max(apres[0] - avant[2], avant[0] - apres[2]) * taille[0]
    ecart_y = max(apres[1] - avant[3], avant[1] - apres[3]) * taille[1]
    cote = max((avant[2] - avant[0]) * taille[0], (avant[3] - avant[1]) * taille[1])
    return max(ecart_x, ecart_y) > 0.6 * cote


def _texte_suffisant(page: Any, mots: list[MotTexte]) -> bool:
    lettres = "".join(m.texte for m in mots)
    if not any(c.isalnum() for c in lettres):
        return False
    # Une police sans table de correspondance donne des caractères inutilisables.
    inconnus = sum(c == "\ufffd" or "\ue000" <= c <= "\uf8ff" for c in lettres)
    if inconnus / len(lettres) > 0.1:
        return False
    # Un scan porte parfois un tampon ou un numéro en texte : le contenu est dans l'image.
    return len(lettres) >= _TEXTE_COURT or _part_image(page) < _IMAGE_DOMINANTE


def _part_image(page: Any) -> float:
    largeur, hauteur = page.get_size()
    surface = 0.0
    for objet in page.get_objects(filter=[brut.FPDF_PAGEOBJ_IMAGE]):
        g, b, d, h = objet.get_bounds()
        surface = max(surface, abs((d - g) * (h - b)))
    return surface / (largeur * hauteur) if largeur and hauteur else 0.0


def _invisible(page: Any) -> bool:
    modes = [
        brut.FPDFTextObj_GetTextRenderMode(objet)
        for objet in page.get_objects(filter=[brut.FPDF_PAGEOBJ_TEXT])
    ]
    return bool(modes) and modes.count(brut.FPDF_TEXTRENDERMODE_INVISIBLE) > len(modes) / 2
