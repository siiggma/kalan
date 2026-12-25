"""OCR de l'imprimé et nettoyage, avec les vrais modèles."""

from pathlib import Path

import fabrique
import pytest
from PIL import Image
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

from kalan import CodeErreur, Kalan, profils
from kalan.modeles import Page
from kalan.ocr.ppocr import PpOcr

ATTENDUS = [mot for ligne in fabrique.LIGNES for mot in ligne.split()]


def _page(moteur: Kalan, image: Image.Image, dossier: Path) -> Page:
    chemin = dossier / "scan.png"
    image.save(chemin)
    return moteur.lire(chemin).pages[0]


def _part_exacte(page: Page) -> float:
    reste = [m.texte for m in page.mots]
    trouves = 0
    for mot in ATTENDUS:
        if mot in reste:
            reste.remove(mot)
            trouves += 1
    return trouves / len(ATTENDUS)


def test_scan_propre(moteur: Kalan, tmp_path: Path) -> None:
    page = _page(moteur, fabrique.scan(), tmp_path)
    assert page.source == "ocr"
    assert page.modele == "pp-ocrv6-small"
    assert page.erreur is None
    assert page.rotation == 0
    assert page.langue == "fr"
    assert (page.largeur, page.hauteur) == pytest.approx((595, 842), abs=1)
    assert _part_exacte(page) >= 0.95
    textes = {m.texte for m in page.mots}
    assert {"crédit", "Échéance", "Côte", "né", "château.", "Reçu", "100001"} <= textes


def test_position_des_mots(moteur: Kalan, tmp_path: Path) -> None:
    page = _page(moteur, fabrique.scan(), tmp_path)
    gauche, haut, _, bas = next(m for m in page.mots if m.texte == "Demande").position
    assert gauche == pytest.approx(150 / 1654, abs=0.01)
    assert haut < 220 / 2339 < bas


@pytest.mark.parametrize("degres", [90, 180, 270])
def test_page_couchee_ou_a_l_envers(moteur: Kalan, tmp_path: Path, degres: int) -> None:
    page = _page(moteur, fabrique.scan().rotate(-degres, expand=True), tmp_path)
    assert page.rotation % 360 == 360 - degres
    assert page.largeur < page.hauteur
    assert _part_exacte(page) >= 0.95


@pytest.mark.parametrize("degres", [-7, 2])
def test_page_penchee(moteur: Kalan, tmp_path: Path, degres: float) -> None:
    page = _page(moteur, fabrique.scan_penche(degres), tmp_path)
    assert page.rotation == pytest.approx(-degres, abs=0.4)
    assert _part_exacte(page) >= 0.9


def test_ombre(moteur: Kalan, tmp_path: Path) -> None:
    assert _part_exacte(_page(moteur, fabrique.scan_ombre(), tmp_path)) >= 0.95


def test_page_vide(moteur: Kalan, tmp_path: Path) -> None:
    page = _page(moteur, Image.new("RGB", (1654, 2339), (240, 238, 230)), tmp_path)
    assert page.erreur is not None
    assert page.erreur.code is CodeErreur.PAGE_ILLISIBLE
    assert page.erreur.message == "Page vide"


def test_petit_texte_n_est_pas_une_page_vide(moteur: Kalan, tmp_path: Path) -> None:
    page = _page(moteur, fabrique.scan(["Page 3"], taille=24), tmp_path)
    assert page.erreur is None
    assert [m.texte for m in page.mots] == ["Page", "3"]


def test_mot_isole_en_bas_de_page(moteur: Kalan, tmp_path: Path) -> None:
    lignes = [*fabrique.LIGNES, *[""] * 15, "Signature"]
    page = _page(moteur, fabrique.scan(lignes), tmp_path)
    assert page.mots[-1].texte == "Signature"
    assert page.mots[-1].position[1] > 0.85


def test_page_courte_a_l_envers(moteur: Kalan, tmp_path: Path) -> None:
    page = _page(moteur, fabrique.scan(["Première page"]).rotate(180), tmp_path)
    assert [m.texte for m in page.mots] == ["Première", "page"]
    assert page.rotation == 180


def test_scan_trop_flou(moteur: Kalan, tmp_path: Path) -> None:
    page = _page(moteur, fabrique.scan_flou(14), tmp_path)
    assert page.erreur is not None
    assert page.erreur.code is CodeErreur.PAGE_ILLISIBLE


def test_pdf_mixte(moteur: Kalan, tmp_path: Path) -> None:
    chemin = fabrique.pdf(tmp_path / "a.pdf", [fabrique.LIGNES, fabrique.scan()])
    document = moteur.lire(chemin)
    assert [p.source for p in document.pages] == ["texte", "ocr"]
    assert [p.numero for p in document.pages] == [1, 2]
    assert _part_exacte(document.pages[1]) >= 0.95


def test_scan_avec_numero_en_texte(moteur: Kalan, tmp_path: Path) -> None:
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfgen.canvas import Canvas

    chemin = tmp_path / "a.pdf"
    toile = Canvas(str(chemin), pagesize=fabrique.A4)
    toile.drawImage(ImageReader(fabrique.scan()), 0, 0, *fabrique.A4)
    toile.drawString(500, 30, "Page 1")
    toile.save()
    assert moteur.lire(chemin).pages[0].source == "ocr"


def test_tiff_de_plusieurs_pages(moteur: Kalan, tmp_path: Path) -> None:
    chemin = tmp_path / "a.tif"
    pages = [fabrique.scan(["Première page"]), fabrique.scan(["Deuxième page"])]
    pages[0].save(chemin, save_all=True, append_images=pages[1:])
    assert moteur.lire(chemin).texte() == "Première page\n\nDeuxième page"


def test_pages_en_parallele_dans_l_ordre(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(profils, "_processeurs", lambda: 8)
    pages: list[list[str] | Image.Image] = [
        fabrique.scan([f"Page numéro {i}"]) for i in range(1, 6)
    ]
    chemin = fabrique.pdf(tmp_path / "a.pdf", pages)
    moteur = Kalan(profil="cpu_16go")
    assert moteur.profil.pages_en_parallele == 2
    document = moteur.lire(chemin)
    assert [p.mots[-1].texte for p in document.pages] == ["1", "2", "3", "4", "5"]


def test_un_scan_deja_lu_par_un_autre_logiciel_est_relu(moteur: Kalan, tmp_path: Path) -> None:
    """Le texte invisible posé sur l'image peut être faux : l'image fait foi."""
    toile = Canvas(str(tmp_path / "a.pdf"), pagesize=A4)
    toile.drawImage(ImageReader(fabrique.scan()), 0, 0, *A4)
    texte = toile.beginText(72, 700)
    texte.setTextRenderMode(3)
    for _ in range(12):
        texte.textLine("Texte mal lu par un autre logiciel 00L19S")
    toile.drawText(texte)
    toile.save()
    lue = moteur.lire(tmp_path / "a.pdf").pages[0]
    assert lue.source == "ocr"
    assert _part_exacte(lue) > 0.9
    assert "00L19S" not in " ".join(m.texte for m in lue.mots)


def test_une_ligne_n_est_jamais_retournee_seule(
    moteur: Kalan, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Le sens est voté par toute la page. Ligne par ligne, « 551700 » devenait « 00L19S »."""
    demandes = []
    appeler = PpOcr._appeler

    def noter(self: PpOcr, image: object, **options: bool) -> object:
        demandes.append(options)
        return appeler(self, image, **options)

    monkeypatch.setattr(PpOcr, "_appeler", noter)
    _page(moteur, fabrique.scan(), tmp_path)
    lectures = [d for d in demandes if d.get("use_rec")]
    assert lectures
    assert not any(d["use_cls"] for d in lectures)
