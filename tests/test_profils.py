"""Détection de la machine, calibrage, budget de cœurs et mode sûr."""

from pathlib import Path
from typing import ClassVar

import numpy as np
import pytest

from kalan import Kalan, profils
from kalan.erreurs import CodeErreur, ErreurKalan
from kalan.ocr import Image, MotLu, Quadrilateres
from kalan.profils import Profil, calibrage, detection

_GO = 1024**3


class FauxOcr:
    nom = "faux"
    absents: ClassVar[set[str]] = set()
    differents: ClassVar[set[str]] = set()

    def __init__(self, profil: Profil) -> None:
        if profil.moteur in self.absents:
            raise ErreurKalan(CodeErreur.MODELE_INDISPONIBLE, "absent")
        self._profil = profil

    def zones(self, image: Image) -> Quadrilateres:
        return np.empty((0, 4, 2))

    def a_l_envers(self, image: Image, zones: Quadrilateres) -> bool:
        return False

    def lire(self, image: Image) -> list[MotLu]:
        texte = "autre" if self._profil.moteur in self.differents else "Bonjour"
        return [MotLu(texte, (10, 10, 60, 30), 0.99)]


@pytest.fixture
def faux(monkeypatch: pytest.MonkeyPatch) -> type[FauxOcr]:
    for nom in ("absents", "differents"):
        monkeypatch.setattr(FauxOcr, nom, set())
    monkeypatch.setattr(detection, "coeurs_permis", lambda: 8)
    monkeypatch.setattr(detection, "memoire_libre", lambda: 32 * _GO)
    monkeypatch.setattr(detection, "moteurs", lambda: {"openvino": "1", "onnxruntime": "1"})
    return FauxOcr


PAGE = [np.zeros((50, 100, 3), np.uint8)]


def fixer(monkeypatch: pytest.MonkeyPatch, temps: dict[tuple[str, int], float]) -> None:
    vraie = calibrage._mesurer

    def mesurer(fabrique, profil, images):  # type: ignore[no-untyped-def]
        _, lus = vraie(fabrique, profil, images)
        return temps[profil.moteur, profil.pages_en_parallele], lus

    monkeypatch.setattr(calibrage, "_mesurer", mesurer)


LENT = {(m, n): 9.0 for m in ("openvino", "onnxruntime") for n in (1, 2, 4)}


def test_le_plus_rapide_est_garde(faux: type[FauxOcr], monkeypatch: pytest.MonkeyPatch) -> None:
    fixer(monkeypatch, LENT | {("onnxruntime", 2): 1.0})
    fait = calibrage.calibrer(faux, PAGE)
    assert (fait.moteur, fait.pages_en_parallele) == ("onnxruntime", 2)
    assert len(fait.mesures) == 6


def test_un_gain_minuscule_ne_change_rien(
    faux: type[FauxOcr], monkeypatch: pytest.MonkeyPatch
) -> None:
    fixer(monkeypatch, LENT | {("openvino", 4): 8.9})
    fait = calibrage.calibrer(faux, PAGE)
    assert (fait.moteur, fait.pages_en_parallele) == ("openvino", 1)


def test_un_texte_different_est_ecarte(
    faux: type[FauxOcr], monkeypatch: pytest.MonkeyPatch
) -> None:
    fixer(monkeypatch, LENT | {("onnxruntime", 1): 0.1})
    faux.differents.add("onnxruntime")
    assert calibrage.calibrer(faux, PAGE).moteur == "openvino"


def test_un_moteur_absent_est_passe(faux: type[FauxOcr]) -> None:
    faux.absents.add("openvino")
    fait = calibrage.calibrer(faux, PAGE)
    assert fait.moteur == "onnxruntime"
    assert fait.mesures[0].raison == "ErreurKalan"
    faux.absents.add("onnxruntime")
    with pytest.raises(ErreurKalan):
        calibrage.calibrer(faux, PAGE)


def test_un_calibrage_perime_n_est_pas_suivi(
    faux: type[FauxOcr], monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    fixer(monkeypatch, LENT | {("onnxruntime", 4): 1.0})
    chemin = tmp_path / "calibrage.json"
    calibrage.ecrire(chemin, calibrage.calibrer(faux, PAGE))
    assert profils.choisir("auto", chemin) == Profil("calibre", 4, "onnxruntime")
    assert profils.choisir("cpu_8go", chemin).nom == "cpu_8go", "un réglage imposé l'emporte"
    assert profils.repartir("auto", chemin).lecteurs == 4
    monkeypatch.setattr(detection, "coeurs_permis", lambda: 2)
    assert profils.choisir("auto", chemin).nom != "calibre"
    chemin.write_text("{", encoding="utf-8")
    assert profils.choisir("auto", chemin).nom != "calibre"
    assert profils.choisir("auto", tmp_path / "absent.json").nom != "calibre"


@pytest.mark.parametrize(
    ("coeurs", "memoire", "lecteurs", "chacun"),
    [(1, 8, 1, 1), (4, 16, 1, 4), (8, 32, 2, 4), (16, 64, 4, 4), (32, 16, 4, 8), (16, 8, 1, 16)],
)
def test_nombre_de_lecteurs(
    monkeypatch: pytest.MonkeyPatch, coeurs: int, memoire: int, lecteurs: int, chacun: int
) -> None:
    monkeypatch.setattr(profils, "gpu_disponible", lambda: False)
    monkeypatch.setattr(profils, "_processeurs", lambda: coeurs)
    monkeypatch.setattr(profils, "memoire_totale", lambda: memoire * _GO)
    parts = profils.repartir()
    assert (parts.lecteurs, parts.profil.budget) == (lecteurs, chacun)
    assert parts.lecteurs * parts.profil.fils_par_page <= coeurs


def test_limite_de_coeurs(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(profils, "_processeurs", lambda: 16)
    parts = profils.repartir("cpu_16go", lecteurs=2, coeurs=6)
    assert (parts.lecteurs, parts.profil.fils_par_page, parts.choix) == (2, 3, "manuel")
    assert profils.repartir("cpu_8go", coeurs=99).profil.budget == 16
    with pytest.raises(ValueError):
        profils.repartir(lecteurs=0)


def test_mode_sur() -> None:
    parts = profils.repartir("sur", lecteurs=8)
    assert (parts.lecteurs, parts.profil.moteur, parts.choix) == (1, "onnxruntime", "mode sûr")


def test_openvino_absent_ne_bloque_pas_la_lecture(faux: type[FauxOcr]) -> None:
    faux.absents.add("openvino")
    kalan = Kalan("cpu_8go", ocr=faux)
    assert kalan._emprunter().nom == "faux"
    assert kalan.profil.moteur == "onnxruntime"
    faux.absents.add("onnxruntime")
    with pytest.raises(ErreurKalan):
        Kalan("cpu_8go", ocr=faux)._emprunter()


@pytest.mark.parametrize(
    ("contenu", "attendu"), [("200000 100000", 2), ("150000 100000", 2), ("max 100000", 64)]
)
def test_quota_d_un_conteneur(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, contenu: str, attendu: int
) -> None:
    (tmp_path / "cpu.max").write_text(contenu, encoding="ascii")
    monkeypatch.setattr(detection, "_GROUPE", tmp_path)
    monkeypatch.setattr(detection.psutil, "cpu_count", lambda logical=True: 64)
    monkeypatch.setattr(detection.psutil.Process, "cpu_affinity", lambda _: list(range(64)))
    assert detection.coeurs_permis() == attendu


def test_affinite_respectee(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setattr(detection, "_GROUPE", tmp_path)
    monkeypatch.setattr(detection.psutil, "cpu_count", lambda logical=True: 8)
    monkeypatch.setattr(detection.psutil.Process, "cpu_affinity", lambda _: [0, 3])
    assert detection.coeurs_permis() == 2


def test_la_machine_se_decrit() -> None:
    ici = detection.machine()
    assert ici.processeur and ici.marque
    assert 1 <= ici.coeurs_permis <= ici.coeurs_logiques
    assert 0 < ici.memoire_libre <= ici.memoire_totale
    assert "onnxruntime" in ici.moteurs


def test_calibrage_avec_les_vrais_moteurs(monkeypatch: pytest.MonkeyPatch) -> None:
    """Une petite page suffit : le but est de voir que les deux moteurs lisent pareil."""
    monkeypatch.setattr(calibrage, "_partages", lambda: [1])
    monkeypatch.setattr(calibrage, "_PASSAGES", 1)
    fait = calibrage.calibrer(pages=calibrage._pages()[:1])
    assert [m.meme_texte for m in fait.mesures] == [True, True]
    assert fait.valable()
