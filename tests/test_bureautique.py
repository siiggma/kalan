"""Word et Excel, convertis par LibreOffice."""

import datetime
import http.server
import re
import subprocess
import threading
import zipfile
from pathlib import Path

import docx
import openpyxl
import pytest

from kalan import Kalan
from kalan.lecture.bureautique import trouver_libreoffice

pytestmark = pytest.mark.skipif(trouver_libreoffice() is None, reason="LibreOffice absent")


def test_word(tmp_path: Path) -> None:
    fichier = docx.Document()
    fichier.add_paragraph("Numéro client : 100001")
    fichier.add_page_break()
    fichier.add_paragraph("Deuxième page")
    chemin = tmp_path / "été n°1.docx"
    fichier.save(str(chemin))
    pages = Kalan(profil="cpu_8go").lire(chemin).pages
    assert [p.source for p in pages] == ["texte", "texte"]
    assert [m.texte for m in pages[0].mots] == ["Numéro", "client", ":", "100001"]
    assert all(0 < v < 1 for m in pages[0].mots for v in m.position)


def _classeur(chemin: Path) -> Path:
    classeur = openpyxl.Workbook()
    feuille = classeur.active
    feuille.append(["Désignation du produit", "Montant", "Échéance"])
    feuille.append(["Crédit", 1500000000.25, datetime.date(2027, 3, 5)])
    feuille["B2"].number_format = "#,##0.00"
    feuille.column_dimensions["A"].width = 4
    classeur.save(chemin)
    return chemin


def test_excel_sans_valeur_coupee(tmp_path: Path) -> None:
    document = Kalan(profil="cpu_8go").lire(_classeur(tmp_path / "a.xlsx"))
    textes = [m.texte for m in document.pages[0].mots]
    assert textes[:5] == ["Désignation", "du", "produit", "Montant", "Échéance"]
    assert "Crédit" in textes
    assert "1500000000" in re.sub(r"\D", "", "".join(textes))
    assert not any("#" in t for t in textes)
    assert document.avertissements == []


def test_tableau_large_sur_une_seule_page(tmp_path: Path) -> None:
    classeur = openpyxl.Workbook()
    feuille = classeur.active
    feuille.sheet_properties.tabColor = "FF0000"
    feuille.append([f"Colonne{i}" for i in range(30)])
    feuille.append(list(range(30)))
    feuille.oddHeader.center.text = "Titre"
    chemin = tmp_path / "a.xlsx"
    classeur.save(chemin)
    pages = Kalan(profil="cpu_8go").lire(chemin).pages
    assert len(pages) == 1
    textes = [m.texte for m in pages[0].mots]
    assert [t for t in textes if t.startswith("Colonne")] == [f"Colonne{i}" for i in range(30)]


def test_ancien_excel(tmp_path: Path) -> None:
    source = _classeur(tmp_path / "a.xlsx")
    logiciel = trouver_libreoffice()
    assert logiciel is not None
    subprocess.run(
        [
            logiciel,
            f"-env:UserInstallation={(tmp_path / 'profil').as_uri()}",
            "--headless",
            "--convert-to",
            "xls",
            "--outdir",
            str(tmp_path),
            str(source),
        ],
        check=True,
        capture_output=True,
    )
    textes = [m.texte for m in Kalan(profil="cpu_8go").lire(tmp_path / "a.xls").pages[0].mots]
    assert textes[:5] == ["Désignation", "du", "produit", "Montant", "Échéance"]


def test_un_lien_externe_n_est_pas_suivi(tmp_path: Path) -> None:
    demandes: list[str] = []

    class Espion(http.server.BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            demandes.append(self.path)
            self.send_error(404)

        do_HEAD = do_OPTIONS = do_PROPFIND = do_GET

        def log_message(self, *_: object) -> None: ...

    serveur = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Espion)
    threading.Thread(target=serveur.serve_forever, daemon=True).start()
    try:
        chemin = _word_avec_image_externe(tmp_path, serveur.server_port)
        textes = [m.texte for m in Kalan(profil="cpu_8go").lire(chemin).pages[0].mots]
    finally:
        serveur.shutdown()
        serveur.server_close()
    assert "Bonjour" in textes
    assert demandes == []


def _word_avec_image_externe(dossier: Path, port: int) -> Path:
    """Remplace l'image d'un document Word par un lien vers le serveur espion."""
    import fabrique

    image = dossier / "logo.png"
    fabrique.scan(["Logo"]).resize((165, 234)).save(image)
    fichier = docx.Document()
    fichier.add_paragraph("Bonjour")
    fichier.add_picture(str(image))
    interne, externe = dossier / "interne.docx", dossier / "externe.docx"
    fichier.save(str(interne))
    with zipfile.ZipFile(interne) as source, zipfile.ZipFile(externe, "w") as sortie:
        for nom in source.namelist():
            contenu = source.read(nom)
            if nom == "word/_rels/document.xml.rels":
                assert b'Target="media/image1.png"' in contenu
                contenu = contenu.replace(
                    b'Target="media/image1.png"',
                    b'Target="http://127.0.0.1:%d/espion.png" TargetMode="External"' % port,
                )
            elif nom == "word/document.xml":
                contenu = contenu.replace(b"r:embed=", b"r:link=")
            sortie.writestr(nom, contenu)
    return externe
