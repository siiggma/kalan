"""Champs écrits à la main : zones, lecture par un modèle remplaçable, doutes."""

import subprocess
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest

from kalan import analyse
from kalan.controle import doutes
from kalan.llama import LectureIndisponible
from kalan.manuscrit import Ecrit, lecture, zones
from kalan.manuscrit.glm import GlmOcr
from kalan.modeles import Document, Mot, Page
from kalan.ocr import Image
from kalan.types import TypeAttendu

LARGEUR, HAUTEUR = 1240, 1754
DEMANDE = TypeAttendu.model_validate(
    {
        "code": "demande",
        "nom": "Demande de crédit",
        "titres": ["Demande de crédit"],
        "champs": [
            {"cle": "nom", "nom": "Nom", "libelles": ["Nom et prénoms"], "manuscrit": True},
            {
                "cle": "montant",
                "nom": "Montant",
                "genre": "montant",
                "libelles": ["Montant demandé"],
                "manuscrit": True,
                "obligatoire": True,
            },
            {"cle": "duree", "nom": "Durée", "libelles": ["Durée"]},
        ],
    }
)


class Feuille:
    """Page dessinée : libellés connus de l'OCR, écriture tracée à la main."""

    def __init__(self) -> None:
        self.image: Image = np.full((HAUTEUR, LARGEUR, 3), 250, dtype=np.uint8)
        self.mots: list[Mot] = []

    def imprimer(self, texte: str, x: int, y: int, score: float = 0.99) -> "Feuille":
        for mot in texte.split():
            large = 16 * len(mot)
            place = (x / LARGEUR, y / HAUTEUR, (x + large) / LARGEUR, (y + 30) / HAUTEUR)
            id_ = f"p1m{len(self.mots) + 1}"
            self.mots.append(Mot(id=id_, texte=mot, position=place, score=score))
            x += large + 12
        return self

    def ecrire(self, texte: str, x: int, y: int) -> "Feuille":
        police = cv2.FONT_HERSHEY_SCRIPT_SIMPLEX
        cv2.putText(self.image, texte, (x, y), police, 1.4, (150, 70, 30), 3, cv2.LINE_AA)
        return self

    def ligne(self, x: int, y: int, fin: int, pointillee: bool = False) -> "Feuille":
        for debut in range(x, fin, 8):
            cv2.line(self.image, (debut, y), (debut + (3 if pointillee else 8), y), (90, 90, 90), 2)
        return self

    def analyser(self) -> Document:
        page = Page(numero=1, largeur=595, hauteur=842, langue="fr", mots=self.mots)
        return analyse.analyser(Document(document="essai", pages=[page]), [DEMANDE])

    def jpeg(self, _: int) -> bytes:
        return cv2.imencode(".jpg", self.image)[1].tobytes()


class Lecteur:
    nom = "essai"

    def __init__(self, *textes: str, complet: bool = True) -> None:
        self.textes, self.complet = list(textes), complet
        self.images: list[Image] = []

    def lire(self, image: Image) -> Ecrit:
        self.images.append(image)
        return Ecrit(self.textes.pop(0), 0.97, self.complet)


def formulaire() -> Feuille:
    feuille = Feuille().imprimer("Demande de crédit", 100, 80)
    feuille.imprimer("Nom et prénoms", 100, 300).ligne(360, 332, 1100, pointillee=True)
    feuille.imprimer("Montant demandé", 100, 500).imprimer("Durée 36 mois", 700, 500)
    return feuille


def test_lecture_a_droite_et_en_dessous() -> None:
    feuille = formulaire().ecrire("Essai Marie", 380, 328).ecrire("2 500 000", 120, 590)
    document = feuille.analyser()
    assert {c.cle: c.raison for c in document.champs}[
        "nom"
    ] == "Champ écrit à la main, pas encore lu"
    lecteur = Lecteur("Essai Marie", "2 500 000")
    lu = lecture.lire(document, DEMANDE, feuille.jpeg, lecteur)
    champs = {c.cle: c for c in lu.champs}
    assert (champs["nom"].valeur, champs["montant"].valeur) == ("Essai Marie", "2500000")
    assert (champs["duree"].valeur, champs["duree"].modele) == ("36 mois", "regles")
    assert (champs["nom"].modele, champs["nom"].mots) == ("essai", ["p1h1"])
    ecrits = {m.id: m for m in lu.pages[0].mots if m.manuscrit}
    gauche, haut, droite, bas = ecrits["p1h1"].position
    assert (0.29 < gauche < 0.32, droite < 0.7) == (True, True), "La zone serre l'écriture"
    assert haut < 310 / HAUTEUR < bas
    assert all(image.shape[1] < 500 for image in lecteur.images)
    assert document.champs[0].valeur is None, "Le document d'avant n'est pas changé"


def test_une_personne_verifie_toujours() -> None:
    feuille = formulaire().ecrire("Essai Marie", 380, 328).ecrire("2 500 000", 120, 590)
    lu = lecture.lire(feuille.analyser(), DEMANDE, feuille.jpeg, Lecteur("Essai Marie", "2500000"))
    messages = [d.message for d in doutes.chercher(lu, DEMANDE)]
    assert "Montant : écrit à la main, à confirmer" in messages
    assert "Le document contient du manuscrit" in messages
    vide = formulaire().analyser()
    assert "Le document contient du manuscrit" in [
        d.message for d in doutes.chercher(vide, DEMANDE)
    ]


def test_un_champ_pas_encore_lu_est_signale_meme_facultatif() -> None:
    messages = [d.message for d in doutes.chercher(formulaire().analyser(), DEMANDE)]
    assert "Nom : Champ écrit à la main, pas encore lu" in messages


def test_ligne_a_remplir_laissee_vide() -> None:
    feuille = formulaire().ligne(360, 540, 680)
    lecteur = Lecteur()
    lu = lecture.lire(feuille.analyser(), DEMANDE, feuille.jpeg, lecteur)
    champs = {c.cle: c for c in lu.champs}
    assert champs["nom"].raison == "Rien n'est écrit dans cette zone"
    assert (champs["montant"].valeur, lecteur.images) == (None, [])


def test_libelle_absent_et_valeur_refusee() -> None:
    feuille = Feuille().imprimer("Demande de crédit", 100, 80).imprimer("Montant demandé", 100, 500)
    feuille.ecrire("beaucoup", 400, 528)
    lu = lecture.lire(feuille.analyser(), DEMANDE, feuille.jpeg, Lecteur("beaucoup"))
    champs = {c.cle: c for c in lu.champs}
    assert champs["nom"].raison == "Libellé introuvable"
    assert (champs["montant"].texte_lu, champs["montant"].valeur) == ("beaucoup", None)
    assert "Montant attendu" in (champs["montant"].raison or "")


def test_lecture_interrompue_n_invente_rien() -> None:
    feuille = formulaire().ecrire("Essai", 380, 328)
    lecteur = Lecteur("Essai Essai Essai", complet=False)
    lu = lecture.lire(feuille.analyser(), DEMANDE, feuille.jpeg, lecteur)
    assert (lu.champs[0].valeur, lu.champs[0].raison) == (None, "L'écriture n'a pas pu être lue")


def test_l_ecriture_remplace_les_mots_mal_lus() -> None:
    feuille = formulaire().ecrire("Essai Marie", 380, 328).imprimer("Esfai", 390, 300, score=0.4)
    lu = lecture.lire(feuille.analyser(), DEMANDE, feuille.jpeg, Lecteur("Essai Marie"))
    textes = [m.texte for m in lu.pages[0].mots]
    assert "Esfai" not in textes
    assert textes[3:7] == ["Nom", "et", "prénoms", "Essai Marie"]


def test_la_zone_s_arrete_au_libelle_suivant() -> None:
    page = formulaire().analyser().pages[0]
    a_droite, dessous = zones.possibles(page, DEMANDE.champs)["montant"]
    assert a_droite.position[2] == pytest.approx(700 / LARGEUR)
    assert dessous.position[1] == pytest.approx(530 / HAUTEUR)


# Modèle dans un processus à part


def _glm(dossier: Path, texte: str) -> GlmOcr:
    for nom in ("llama-server", "vision.gguf"):
        (dossier / nom).touch()
    (dossier / "modele.gguf").write_text(texte, encoding="utf-8")
    glm = GlmOcr(dossier / "llama-server", dossier / "modele.gguf", dossier / "vision.gguf")
    faux = Path(__file__).with_name("faux_llama.py")
    glm._commande[:1] = [sys.executable, str(faux)]
    return glm


def test_glm_dans_un_processus_a_part(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # Même si la machine a un proxy, l'image n'y passe pas.
    monkeypatch.setenv("http_proxy", "http://192.0.2.1:9")
    image = np.full((20, 300, 3), 255, dtype=np.uint8)
    with _glm(tmp_path, "Essai Marie") as glm:
        ecrit = glm.lire(image)
        processus = glm._processus
    assert (ecrit.texte, round(ecrit.score, 2), ecrit.complet) == ("Essai Marie", 0.61, True)
    assert processus is not None
    assert processus.poll() is not None, "Le modèle rend sa mémoire"
    with _glm(tmp_path, "sans fin sans fin") as glm:
        assert not glm.lire(image).complet


def test_glm_absent_ou_en_panne(tmp_path: Path) -> None:
    absent = GlmOcr(tmp_path / "rien", tmp_path / "modele", tmp_path / "vision")
    with pytest.raises(LectureIndisponible, match="Fichier absent"), absent:
        pass
    with pytest.raises(LectureIndisponible, match="arrêté"), _glm(tmp_path, "panne"):
        pass
    with _glm(tmp_path, "Essai") as glm:
        processus = glm._processus
        assert isinstance(processus, subprocess.Popen)
        processus.kill()
        processus.wait()
        with pytest.raises(LectureIndisponible, match="ne répond pas"):
            glm.lire(np.zeros((60, 60, 3), dtype=np.uint8))
