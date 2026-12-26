"""Lit un PDF page par page : texte déjà présent, sinon image pour l'OCR."""

import ctypes
import math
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
from kalan.modeles import Vertical
from kalan.ocr import Boite, Image

RESOLUTION = 200
_REPERE = 100_000
_IMAGE_DOMINANTE = 0.5
_TEXTE_COURT = 100
_IMAGE_LISIBLE = (30.0, 8.0)
"""En points. Une image plus petite est une puce ou une icône, pas du texte."""
_ECART_MORCEAUX = 2.0
_IMAGES_MAXIMUM = 8


@dataclass(frozen=True)
class MotTexte:
    texte: str
    position: tuple[float, float, float, float]
    vertical: Vertical | None = None


@dataclass(frozen=True)
class PageSource:
    """Une page prête à lire. Quand `mots` est rempli, `image` sert seulement à la montrer."""

    numero: int
    largeur: float
    hauteur: float
    mots: list[MotTexte] | None = None
    image: Image | None = None
    images: tuple[Boite, ...] = ()
    """Images posées dans une page de texte : un logo ou un tampon peut contenir du texte."""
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
            # Sous un texte invisible, l'image est un scan qu'un autre OCR a déjà lu, bien ou mal.
            # Kalan le relit : il redresse la page, et connaît alors le score de chaque mot.
            relu = _invisible(page) and _part_image(page) >= _IMAGE_DOMINANTE
            if not relu and _texte_suffisant(page, mots):
                boites = _images_a_lire(page)
                image = _image(page, limites) if montrer or boites else None
                return PageSource(numero, largeur, hauteur, mots, image, boites)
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
    sens: list[Vertical | None] = []
    taille = page.get_size()

    def fermer() -> None:
        if lettres and boites:
            bords = np.array(boites)
            position = (*bords[:, :2].min(axis=0), *bords[:, 2:].max(axis=0))
            g, h, d, b = (min(1.0, max(0.0, float(v))) for v in position)
            if d > g and b > h:
                mots.append(MotTexte("".join(lettres), (g, h, d, b), sens[0]))
        lettres.clear()
        boites.clear()
        sens.clear()

    with closing(page.get_textpage()) as texte:
        # Certains caractères occupent deux unités : on lit donc un code par caractère.
        for i in range(texte.count_chars()):
            code = brut.FPDFText_GetUnicode(texte, i)
            caractere = chr(code) if 0 < code < 0x110000 else ""
            if not caractere or caractere.isspace() or code < 32:
                fermer()
                continue
            boite = _boite(page, texte, i)
            ici = _sens(page, texte, i)
            if boites and boite and (ici != sens[-1] or _separes(boites[-1], boite, taille)):
                fermer()
            lettres.append(caractere)
            sens.append(ici)
            if boite:
                boites.append(boite)
        fermer()
    return mots


def _sens(page: Any, texte: Any, i: int) -> Vertical | None:
    """Les deux angles sont donnés dans le sens horaire : seul le sens affiché compte."""
    angle = math.degrees(brut.FPDFText_GetCharAngle(texte, i)) + page.get_rotation()
    quart: dict[int, Vertical] = {3: "monte", 1: "descend"}
    return quart.get(round(angle / 90) % 4)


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
    # La plus grande des deux : une virgule est trop petite pour servir de mesure.
    cote = max(max((b[2] - b[0]) * taille[0], (b[3] - b[1]) * taille[1]) for b in (avant, apres))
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
        g, b, d, h = _bornes(objet)
        surface = max(surface, abs((d - g) * (h - b)))
    return surface / (largeur * hauteur) if largeur and hauteur else 0.0


def _bornes(objet: Any) -> tuple[float, float, float, float]:
    """Place sur la page, même si l'objet est rangé dans un groupe qui a son propre repère."""
    g, b, d, h = objet.get_bounds()
    groupe = objet.container
    while groupe is not None:
        g, b, d, h = groupe.get_matrix().on_rect(g, b, d, h)
        groupe = groupe.container
    return g, b, d, h


def _images_a_lire(page: Any) -> tuple[Boite, ...]:
    largeur, hauteur = page.get_size()
    boites: list[Boite] = []
    for objet in page.get_objects(filter=[brut.FPDF_PAGEOBJ_IMAGE]):
        g, b, d, h = _bornes(objet)
        (x0, y0), (x1, y1) = _sur_la_page(page, g, h), _sur_la_page(page, d, b)
        g, d = sorted(min(1.0, max(0.0, x)) for x in (x0, x1))
        h, b = sorted(min(1.0, max(0.0, y)) for y in (y0, y1))
        boites.append((g, h, d, b))
    ecart = (_ECART_MORCEAUX / largeur, _ECART_MORCEAUX / hauteur)
    lisibles = [
        (g, h, d, b)
        for g, h, d, b in _reunir(boites, ecart)
        if (d - g) * largeur >= _IMAGE_LISIBLE[0] and (b - h) * hauteur >= _IMAGE_LISIBLE[1]
    ]
    return (_union(lisibles),) if len(lisibles) > _IMAGES_MAXIMUM else tuple(lisibles)


def _reunir(boites: list[Boite], ecart: tuple[float, float]) -> list[Boite]:
    """Certains logiciels découpent une image en bandes : une ligne serait coupée en deux."""
    reunies: list[Boite] = []
    for boite in boites:
        voisines = [autre for autre in reunies if _se_touchent(boite, autre, ecart)]
        while voisines:
            reunies = [autre for autre in reunies if autre not in voisines]
            boite = _union([boite, *voisines])
            voisines = [autre for autre in reunies if _se_touchent(boite, autre, ecart)]
        reunies.append(boite)
    return reunies


def _se_touchent(a: Boite, b: Boite, ecart: tuple[float, float]) -> bool:
    return (
        max(a[0], b[0]) - min(a[2], b[2]) <= ecart[0]
        and max(a[1], b[1]) - min(a[3], b[3]) <= ecart[1]
    )


def _union(boites: list[Boite]) -> Boite:
    gauches, hauts, droites, bas = zip(*boites, strict=True)
    return min(gauches), min(hauts), max(droites), max(bas)


def _invisible(page: Any) -> bool:
    modes = [
        brut.FPDFTextObj_GetTextRenderMode(objet)
        for objet in page.get_objects(filter=[brut.FPDF_PAGEOBJ_TEXT])
    ]
    return bool(modes) and modes.count(brut.FPDF_TEXTRENDERMODE_INVISIBLE) > len(modes) / 2
