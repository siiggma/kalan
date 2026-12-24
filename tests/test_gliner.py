"""GLiNER lui-même. Sans les fichiers du modèle, seul l'essai du dossier vide est fait.

COLIBRI_ESSAI_GLINER donne le dossier du modèle.
"""

import os
from pathlib import Path

import pytest

from kalan.extraction.gliner import Gliner
from kalan.extraction.libre import ModeleLibreIllisible

_DOSSIER = os.environ.get("COLIBRI_ESSAI_GLINER", "")


def test_dossier_sans_modele(tmp_path: Path) -> None:
    with pytest.raises(ModeleLibreIllisible):
        Gliner(tmp_path)


@pytest.mark.skipif(not _DOSSIER, reason="modèle GLiNER absent")
def test_trouve_un_numero_et_une_date_sans_libelle() -> None:
    gliner = Gliner(Path(_DOSSIER))
    textes = ["Garage Fictif", "Votre facture du 19/01/2026", "Réf. document FA-2026-534"]
    longues = ["Ligne sans intérêt pour cet essai"] * 100
    lus = gliner.chercher([*textes, *longues], ["numéro de facture", "date de facture"])
    numero, date = (lus[q][0] for q in ("numéro de facture", "date de facture"))
    assert textes[numero.ligne][numero.debut : numero.fin] == "FA-2026-534"
    assert textes[date.ligne][date.debut : date.fin] == "19/01/2026"


@pytest.mark.skipif(not _DOSSIER, reason="modèle GLiNER absent")
def test_page_vide_et_ligne_sans_fin() -> None:
    gliner = Gliner(Path(_DOSSIER))
    assert gliner.chercher(["", " "], ["date"]) == {"date": []}
    assert gliner.chercher(["mot " * 3000], ["date"]).keys() == {"date"}
