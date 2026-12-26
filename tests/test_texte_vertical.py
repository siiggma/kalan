"""Un texte couché dans une page droite : dans la marge, ou dans une colonne étroite."""

from pathlib import Path

import fabrique
import pytest
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.pdfgen.canvas import Canvas
from test_zone import lire, regler

from kalan import Kalan
from kalan.modeles import Page
from kalan.texte import lignes

GAUCHE, DROITE = "Référence dossier : 100001 du 24/12/2026", "Contrat numéro : 200002"


def _image(chemin: Path, taille: int) -> Path:
    image = fabrique.scan([f"      {ligne}" for ligne in fabrique.LIGNES])
    police = ImageFont.truetype(str(fabrique.POLICE), taille)
    for texte, x, angle in ((GAUCHE, 60, 90), (DROITE, 1540, -90)):
        bande = Image.new("RGB", (1000, 60), "white")
        ImageDraw.Draw(bande).text((5, 3), texte, font=police, fill="black")
        image.paste(bande.rotate(angle, expand=True), (x, 700))
    image.save(chemin, dpi=(200, 200))
    return chemin


def _pdf(chemin: Path, rotation: int) -> Path:
    toile = Canvas(str(chemin), pagesize=A4)
    toile.setPageRotation(rotation)
    toile.setFont("Helvetica", 11)
    if rotation:
        toile.translate(A4[0], 0)
        toile.rotate(90)
    for i, ligne in enumerate(fabrique.LIGNES):
        toile.drawString(90, 560 - i * 20, ligne)
    for texte, x, y, angle in ((GAUCHE, 40, 200, 90), (DROITE, 550, 500, -90)):
        toile.saveState()
        toile.translate(x, y)
        toile.rotate(angle)
        toile.drawString(0, 0, texte)
        toile.restoreState()
    toile.save()
    return chemin


def _verifier(page: Page) -> None:
    couchees = {ligne.texte for ligne in lignes(page) if ligne.porteurs[0].vertical}  # type: ignore[union-attr]
    assert couchees == {GAUCHE, DROITE}
    assert any(ligne.texte == fabrique.LIGNES[1] for ligne in lignes(page))
    assert lire(regler("numero", "Référence dossier"), page).valeur == "100001"
    assert lire(regler("date", "Référence dossier"), page).valeur == "2026-12-24"
    assert lire(regler("numero", "Contrat numéro"), page).valeur == "200002"
    assert lire(regler("numero", "Numéro client"), page).valeur == "100001"


@pytest.mark.parametrize("taille", [26, 32, 38])
def test_texte_couche_dans_un_scan(moteur: Kalan, tmp_path: Path, taille: int) -> None:
    page = moteur.lire(_image(tmp_path / "page.png", taille)).pages[0]
    _verifier(page)
    # Lue à l'envers d'abord, une ligne couchée ne laisse aucun bout en double.
    lu = "".join(sorted("".join(m.texte for m in page.mots if m.vertical)))
    assert lu == "".join(sorted((GAUCHE + DROITE).replace(" ", "")))


@pytest.mark.parametrize("rotation", [0, 90])
def test_texte_couche_dans_un_pdf(moteur: Kalan, tmp_path: Path, rotation: int) -> None:
    page = moteur.lire(_pdf(tmp_path / "page.pdf", rotation)).pages[0]
    assert page.source == "texte"
    _verifier(page)
