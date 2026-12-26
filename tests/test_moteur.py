"""Format des résultats, profils, langue, commandes et absence de réseau."""

import json
import subprocess
import sys
from io import BytesIO
from pathlib import Path

import fabrique
import psutil
import pytest
from PIL import Image

from kalan import Document, Kalan, langue, profils
from kalan.commandes import principal

# Bloque le réseau avant tout import, puis lit un scan.
_SANS_RESEAU = """
import socket, sys
def bloquer(*a, **k):
    print("RESEAU", a, file=sys.stderr, flush=True)
    raise OSError("réseau interdit")
socket.getaddrinfo = socket.socket.connect = socket.socket.connect_ex = bloquer
from kalan import Kalan
document = Kalan(profil=sys.argv[2]).lire(sys.argv[1])
assert document.pages[0].mots
"""


def test_format_du_json(tmp_path: Path) -> None:
    chemin = fabrique.pdf(tmp_path / "a.pdf", [["Bonjour"]])
    document = Kalan(profil="cpu_8go").lire(chemin)
    contenu = json.loads(document.model_dump_json())
    assert list(contenu) == [
        "version_format",
        "document",
        "type",
        "pages",
        "champs",
        # Ajouté sans changer le numéro : un ancien lecteur du format l'ignore.
        "tableaux",
        "controles",
        "avertissements",
    ]
    assert contenu["version_format"] == 1
    assert contenu["type"] is None
    assert contenu["champs"] == contenu["controles"] == contenu["tableaux"] == []
    assert list(contenu["pages"][0]) == [
        "numero",
        "largeur",
        "hauteur",
        "langue",
        "source",
        "modele",
        "rotation",
        "erreur",
        "mots",
        # Ajoutés sans changer le numéro, comme « tableaux ».
        "codes",
        "traits",
        "dessins_lus",
        "cases",
        "encres",
    ]
    assert Document.model_validate(contenu) == document


def test_meme_fichier_meme_identifiant(tmp_path: Path) -> None:
    un = fabrique.pdf(tmp_path / "a.pdf", [["Bonjour"]])
    deux = tmp_path / "b.pdf"
    deux.write_bytes(un.read_bytes())
    moteur = Kalan(profil="cpu_8go")
    assert moteur.lire(un).document == moteur.lire(deux).document


def test_image_de_chaque_page_redressee(tmp_path: Path) -> None:
    """L'image montrée doit avoir la forme de la page lue, sinon les mots seraient décalés."""
    chemin = fabrique.pdf(
        tmp_path / "a.pdf", [["Bonjour"], fabrique.scan().rotate(90, expand=True)]
    )
    vues: dict[int, bytes] = {}
    document = Kalan(profil="cpu_8go").lire(chemin, vues.__setitem__)
    assert sorted(vues) == [1, 2]
    assert [p.source for p in document.pages] == ["texte", "ocr"]
    for page in document.pages:
        with Image.open(BytesIO(vues[page.numero])) as image:
            assert image.format == "JPEG"
            assert max(image.size) <= 1800
            assert image.width / image.height == pytest.approx(
                page.largeur / page.hauteur, rel=0.01
            )


@pytest.mark.parametrize("profil", ["cpu_8go", "cpu_16go"])
def test_aucun_appel_reseau(tmp_path: Path, profil: str) -> None:
    chemin = tmp_path / "a.png"
    fabrique.scan(["Bonjour"]).save(chemin)
    resultat = subprocess.run(
        [sys.executable, "-c", _SANS_RESEAU, str(chemin), profil],
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    assert resultat.returncode == 0, resultat.stderr
    assert "RESEAU" not in resultat.stderr


@pytest.mark.parametrize(
    ("gpu", "memoire", "attendu"),
    [(False, 8, "cpu_8go"), (False, 15.6, "cpu_16go"), (True, 8, "gpu")],
)
def test_choix_du_profil(
    monkeypatch: pytest.MonkeyPatch, gpu: bool, memoire: float, attendu: str
) -> None:
    monkeypatch.setattr(profils, "gpu_disponible", lambda: gpu)
    monkeypatch.setattr(profils, "memoire_totale", lambda: int(memoire * 1024**3))
    assert profils.choisir().nom == attendu


@pytest.mark.parametrize(
    ("limite", "attendue"), [("2147483648", 2 * 1024**3), ("max", None), ("9" * 18, None)]
)
def test_memoire_d_un_conteneur(
    monkeypatch: pytest.MonkeyPatch, limite: str, attendue: int | None
) -> None:
    monkeypatch.setattr(Path, "read_text", lambda *_, **__: limite)
    machine = psutil.virtual_memory().total
    assert profils.memoire_totale() == (min(attendue, machine) if attendue else machine)


@pytest.mark.parametrize(
    ("coeurs", "pages", "fils"), [(1, 1, 1), (4, 1, 4), (8, 2, 4), (16, 4, 4), (32, 4, 8)]
)
def test_partage_des_coeurs(
    monkeypatch: pytest.MonkeyPatch, coeurs: int, pages: int, fils: int
) -> None:
    monkeypatch.setattr(profils, "_processeurs", lambda: coeurs)
    profil = profils.choisir("cpu_16go")
    assert (profil.pages_en_parallele, profil.fils_par_page) == (pages, fils)
    assert profils.choisir("cpu_8go").pages_en_parallele == 1


def test_un_profil_impose_l_emporte(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(profils, "gpu_disponible", lambda: True)
    assert profils.choisir("cpu_8go").nom == "cpu_8go"


def test_profil_ou_langue_inconnus() -> None:
    with pytest.raises(ValueError, match="Profil inconnu"):
        Kalan(profil="autre")
    with pytest.raises(ValueError, match="Langue"):
        Kalan(langues=["de"])


def test_langue() -> None:
    langues = ("fr", "en")
    assert langue.reconnaitre(["Le", "client", "de", "la", "banque"], langues) == "fr"
    assert langue.reconnaitre(["The", "name", "of", "the", "customer"], langues) == "en"
    assert langue.reconnaitre(["100001"], langues) is None


def test_commande_lire(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    chemin = fabrique.pdf(tmp_path / "a.pdf", [["Reçu à Abidjan", "Deuxième ligne"]])
    assert principal(["lire", str(chemin), "--json"]) == 0
    assert Document.model_validate_json(capsys.readouterr().out).pages[0].mots
    assert principal(["lire", str(chemin)]) == 0
    assert capsys.readouterr().out == "Reçu à Abidjan\nDeuxième ligne\n"


def test_commande_lire_en_erreur(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    chemin = tmp_path / "a.txt"
    chemin.write_text("bonjour", encoding="utf-8")
    assert principal(["lire", str(chemin), "--json"]) == 1
    assert json.loads(capsys.readouterr().out)["erreur"]["code"] == "FORMAT_REFUSE"


def test_commande_mesurer(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    fabrique.pdf(tmp_path / "a.pdf", [["Un"], ["Deux"]])
    (tmp_path / "b.txt").write_text("rien", encoding="utf-8")
    assert principal(["mesurer", str(tmp_path), "--json"]) == 0
    resume = json.loads(capsys.readouterr().out)
    assert resume["pic_memoire_mo"] > 0
    assert [f["pages"] for f in resume["fichiers"]] == [2, 0]
    assert resume["fichiers"][1]["erreur"] == "FORMAT_REFUSE"
