"""Un logo ou un tampon en image, dans une page dont le reste est du texte."""

from collections.abc import Callable
from pathlib import Path

import fabrique
import pytest
from PIL import Image, ImageDraw, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from kalan import Kalan
from kalan.modeles import Page


def tampon(texte: str = "Reçu le 14/11/2026", fond: str = "white", encre: str = "black") -> Image:
    image = Image.new("RGB", (600, 120), fond)
    police = ImageFont.truetype(str(fabrique.POLICE), 44)
    ImageDraw.Draw(image).text((40, 30), texte, font=police, fill=encre)
    return image


def page(chemin: Path, dessiner: Callable[[Canvas], object]) -> Path:
    toile = Canvas(str(chemin), pagesize=A4)
    dessiner(toile)
    toile.setFont("Helvetica", 12)
    for i, ligne in enumerate(fabrique.LIGNES):
        toile.drawString(72, 700 - i * 20, ligne)
    toile.save()
    return chemin


def ajoutes(lue: Page) -> list[str]:
    return [m.texte for m in lue.mots if m.score is not None]


def test_un_tampon_est_lu_a_sa_place(moteur: Kalan, tmp_path: Path) -> None:
    chemin = page(
        tmp_path / "a.pdf", lambda t: t.drawImage(ImageReader(tampon()), 300, 200, 200, 40)
    )
    lue = moteur.lire(chemin).pages[0]
    assert lue.source == "texte"
    assert lue.modele
    assert lue.mots[0].texte == "Demande"
    assert lue.mots[0].score is None
    date = next(m for m in lue.mots if m.texte == "14/11/2026")
    assert date.score is not None
    gauche, haut, droite, bas = date.position
    assert 300 / A4[0] < gauche < droite < 500 / A4[0]
    assert 1 - 240 / A4[1] < haut < bas < 1 - 200 / A4[1]
    assert len({m.id for m in lue.mots}) == len(lue.mots)


def test_un_logo_clair_sur_fond_sombre_est_lu(moteur: Kalan, tmp_path: Path) -> None:
    logo = tampon("Societe Exemple", "#1f5a4c", "white")
    chemin = page(tmp_path / "a.pdf", lambda t: t.drawImage(ImageReader(logo), 60, 760, 200, 40))
    assert " ".join(ajoutes(moteur.lire(chemin).pages[0])) == "Societe Exemple"


def test_une_image_dans_un_groupe_deplace(moteur: Kalan, tmp_path: Path) -> None:
    def dessiner(toile: Canvas) -> None:
        toile.beginForm("groupe")
        toile.drawImage(ImageReader(tampon()), 0, 0, 200, 40)
        toile.endForm()
        toile.translate(300, 200)
        toile.doForm("groupe")
        toile.translate(-300, -200)

    lue = moteur.lire(page(tmp_path / "a.pdf", dessiner)).pages[0]
    date = next(m for m in lue.mots if m.texte == "14/11/2026")
    assert date.position[0] > 300 / A4[0]


def test_une_image_coupee_en_bandes(moteur: Kalan, tmp_path: Path) -> None:
    entiere = tampon()

    def dessiner(toile: Canvas) -> None:
        for i in range(4):
            bande = entiere.crop((0, i * 30, 600, (i + 1) * 30))
            toile.drawImage(ImageReader(bande), 300, 230 - i * 10, 200, 10)

    assert "14/11/2026" in ajoutes(moteur.lire(page(tmp_path / "a.pdf", dessiner)).pages[0])


def test_un_texte_ecrit_sur_une_image_n_est_pas_double(moteur: Kalan, tmp_path: Path) -> None:
    fond = Image.new("RGB", (1190, 1684), "#eef1f8")
    fond.paste(tampon(), (500, 1200))
    chemin = page(tmp_path / "a.pdf", lambda t: t.drawImage(ImageReader(fond), 0, 0, *A4))
    lue = moteur.lire(chemin).pages[0]
    assert [m.texte for m in lue.mots].count("100001") == 1
    assert "14/11/2026" in ajoutes(lue)


@pytest.mark.parametrize("taille", [(20, 20), (200, 6), (200, 40)])
def test_une_icone_ou_une_image_unie_ne_demande_pas_d_ocr(
    taille: tuple[int, int], moteur: Kalan, tmp_path: Path
) -> None:
    image = Image.new("RGB", (100, 100), "#3d52d5")
    chemin = page(tmp_path / "a.pdf", lambda t: t.drawImage(ImageReader(image), 60, 60, *taille))
    lue = moteur.lire(chemin).pages[0]
    assert lue.modele is None
    assert ajoutes(lue) == []
