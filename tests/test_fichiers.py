"""Formats acceptés et codes d'erreur."""

import zipfile
from pathlib import Path

import fabrique
import pytest
from PIL import Image

from kalan import CodeErreur, ErreurKalan, Kalan
from kalan.lecture import bureautique, pdf
from kalan.lecture.formats import Format, Limites, verifier


def _ocr_interdit(_: object) -> None:
    raise AssertionError("Aucun OCR n'était nécessaire")


def _code(chemin: Path, moteur: Kalan | None = None) -> CodeErreur:
    with pytest.raises(ErreurKalan) as erreur:
        (moteur or Kalan(profil="cpu_8go", ocr=_ocr_interdit)).lire(chemin)
    return erreur.value.code


def test_pdf_protege(tmp_path: Path) -> None:
    chemin = fabrique.pdf(tmp_path / "a.pdf", [["Secret"]], encrypt="motdepasse")
    assert _code(chemin) is CodeErreur.FICHIER_PROTEGE


def test_office_protege(tmp_path: Path) -> None:
    chemin = fabrique.ole(tmp_path / "a.docx", "EncryptedPackage")
    assert _code(chemin) is CodeErreur.FICHIER_PROTEGE


@pytest.mark.parametrize(
    "contenu", [b"", b"%PDF-1.7\nrien", b"\x89PNG\r\n\x1a\nrien", b"PK\x03\x04rien"]
)
def test_fichier_endommage(tmp_path: Path, contenu: bytes) -> None:
    chemin = tmp_path / "a.pdf"
    chemin.write_bytes(contenu)
    assert _code(chemin) is CodeErreur.FICHIER_ENDOMMAGE


def test_fichier_absent(tmp_path: Path) -> None:
    assert _code(tmp_path / "absent.pdf") is CodeErreur.FICHIER_ENDOMMAGE


def test_image_coupee(tmp_path: Path) -> None:
    entier = tmp_path / "a.png"
    fabrique.scan().save(entier)
    coupe = tmp_path / "b.png"
    coupe.write_bytes(entier.read_bytes()[:3000])
    assert _code(coupe) is CodeErreur.FICHIER_ENDOMMAGE


def test_extension_trompeuse(tmp_path: Path) -> None:
    programme = tmp_path / "facture.pdf"
    programme.write_bytes(b"MZ\x90\x00" + bytes(100))
    assert _code(programme) is CodeErreur.FORMAT_REFUSE
    vrai = fabrique.pdf(tmp_path / "facture.txt", [["Bonjour"]])
    assert verifier(vrai, Limites()) is Format.PDF


def test_archive_quelconque(tmp_path: Path) -> None:
    chemin = tmp_path / "a.docx"
    with zipfile.ZipFile(chemin, "w") as archive:
        archive.writestr("notes.txt", "rien")
    assert _code(chemin) is CodeErreur.FORMAT_REFUSE


def test_anciens_formats(tmp_path: Path) -> None:
    mot = fabrique.ole(tmp_path / "a", "WordDocument")
    assert verifier(mot, Limites()) is Format.WORD_ANCIEN
    tableau = fabrique.ole(tmp_path / "b", "Workbook")
    assert verifier(tableau, Limites()) is Format.EXCEL_ANCIEN


@pytest.mark.parametrize("limites", [Limites(taille=100), Limites(pages=1)])
def test_fichier_trop_grand(tmp_path: Path, limites: Limites) -> None:
    chemin = fabrique.pdf(tmp_path / "a.pdf", [["Un"], ["Deux"]])
    moteur = Kalan(profil="cpu_8go", limites=limites, ocr=_ocr_interdit)
    assert _code(chemin, moteur) is CodeErreur.FICHIER_TROP_GRAND


def test_image_trop_grande(tmp_path: Path) -> None:
    chemin = tmp_path / "a.png"
    fabrique.scan().save(chemin)
    moteur = Kalan(profil="cpu_8go", limites=Limites(pixels=1000), ocr=_ocr_interdit)
    assert _code(chemin, moteur) is CodeErreur.FICHIER_TROP_GRAND


def test_archive_qui_explose(tmp_path: Path) -> None:
    chemin = tmp_path / "a.docx"
    with zipfile.ZipFile(chemin, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("word/document.xml", bytes(1_000_000))
    moteur = Kalan(profil="cpu_8go", limites=Limites(taille_decompressee=1000))
    assert _code(chemin, moteur) is CodeErreur.FICHIER_TROP_GRAND


def test_modele_indisponible(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    import rapidocr

    def echec(**_: object) -> None:
        raise FileNotFoundError("modèle absent")

    monkeypatch.setattr(rapidocr, "RapidOCR", echec)
    chemin = tmp_path / "a.png"
    fabrique.scan().save(chemin)
    assert _code(chemin, Kalan(profil="cpu_8go")) is CodeErreur.MODELE_INDISPONIBLE


def test_libreoffice_absent(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(bureautique, "trouver_libreoffice", lambda: None)
    chemin = fabrique.ole(tmp_path / "a.doc", "WordDocument")
    assert _code(chemin) is CodeErreur.MODELE_INDISPONIBLE


def test_page_abimee_n_arrete_pas_les_autres(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    chemin = fabrique.pdf(tmp_path / "a.pdf", [["Un"], ["Deux"], ["Trois"]])
    lire, appels = pdf._mots, []

    def deuxieme_abimee(page: object) -> list[pdf.MotTexte]:
        appels.append(page)
        if len(appels) == 2:
            raise pdf.pdfium.PdfiumError("abîmée")
        return lire(page)

    monkeypatch.setattr(pdf, "_mots", deuxieme_abimee)
    pages = Kalan(profil="cpu_8go", ocr=_ocr_interdit).lire(chemin).pages
    assert [p.erreur.code if p.erreur else None for p in pages] == [
        None,
        CodeErreur.PAGE_ILLISIBLE,
        None,
    ]
    assert pages[2].mots[0].texte == "Trois"


def test_pdf_avec_texte_sans_ocr(tmp_path: Path) -> None:
    chemin = fabrique.pdf(tmp_path / "a.pdf", [fabrique.LIGNES])
    page = Kalan(profil="cpu_8go", ocr=_ocr_interdit).lire(chemin).pages[0]
    assert page.source == "texte"
    assert page.modele is None
    assert [m.texte for m in page.mots[:3]] == ["Demande", "de", "crédit"]
    assert all(m.score is None and m.manuscrit is None for m in page.mots)
    assert page.langue == "fr"
    gauche, haut, _, bas = page.mots[0].position
    assert gauche == pytest.approx(72 / 595.3, abs=0.005)
    assert haut < 72 / 841.9 < bas + 0.005


def test_un_montant_n_est_pas_coupe_a_la_virgule(tmp_path: Path) -> None:
    lignes = ["Total HT : 200,17 EUR", "Date : 11.11.2026"]
    chemin = fabrique.pdf(tmp_path / "a.pdf", [lignes])
    page = Kalan(profil="cpu_8go", ocr=_ocr_interdit).lire(chemin).pages[0]
    textes = [m.texte for m in page.mots]
    assert textes == ["Total", "HT", ":", "200,17", "EUR", "Date", ":", "11.11.2026"]


def test_pdf_tourne_garde_des_positions_justes(tmp_path: Path) -> None:
    source = fabrique.pdf(tmp_path / "a.pdf", [fabrique.LIGNES])
    document = pdf.pdfium.PdfDocument(source)
    document[0].set_rotation(90)
    tourne = tmp_path / "b.pdf"
    document.save(tourne)
    document.close()
    page = Kalan(profil="cpu_8go", ocr=_ocr_interdit).lire(tourne).pages[0]
    assert page.largeur > page.hauteur
    # Affichée à 90 degrés, la première ligne descend le long du bord droit.
    premier = next(m for m in page.mots if m.texte == "Demande")
    gauche, haut, droite, bas = premier.position
    assert gauche == pytest.approx(1 - 72 / 841.9, abs=0.02)
    assert haut < 0.15
    assert (bas - haut) * page.hauteur > (droite - gauche) * page.largeur


def test_original_intact(tmp_path: Path) -> None:
    chemin = fabrique.pdf(tmp_path / "a.pdf", [["Bonjour"]])
    avant = chemin.read_bytes()
    Kalan(profil="cpu_8go", ocr=_ocr_interdit).lire(chemin)
    assert chemin.read_bytes() == avant
    assert [f.name for f in tmp_path.iterdir()] == ["a.pdf"]


def test_image_transparente_sur_fond_blanc(tmp_path: Path) -> None:
    from kalan.lecture import images

    chemin = tmp_path / "a.png"
    Image.new("RGBA", (50, 50), (0, 0, 0, 0)).save(chemin)
    page = next(iter(images.ouvrir(chemin, Limites())))
    assert page.image is not None
    assert page.image.min() == 255
