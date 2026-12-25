"""Contrat de l'API : léger, strict pour les demandes, tolérant pour les réponses."""

import subprocess
import sys
from typing import Any

import pytest
from pydantic import ValidationError

from kalan.contrat import STATUTS, Code, Demande, ErreurService, Traitement
from kalan.erreurs import CodeErreur

TYPE = {"code": "facture", "nom": "Facture"}
_LOURDS = "numpy cv2 PIL onnxruntime openvino rapidocr tokenizers psutil pypdfium2 fastapi"


@pytest.mark.parametrize(
    "module",
    "contrat client chaine evaluation controle.doutes controle.regles controle.script"
    " classement.decoupage extraction.proposition extraction.memoire lecture.formats"
    " manuscrit".split(),
)
def test_une_application_n_installe_aucun_modele(module: str) -> None:
    code = (
        f"import sys, kalan.{module}\nprint([m for m in '{_LOURDS}'.split() if m in sys.modules])"
    )
    sortie = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True)
    assert sortie.stdout.strip() == "[]", sortie.stdout + sortie.stderr


@pytest.mark.parametrize(
    "corps",
    [
        {},
        {"cle": "avec espace"},
        {"cle": "a", "inconnu": 1},
        {"cle": "a", "types": [TYPE, TYPE]},
        {"cle": "a", "types": [TYPE], "profil": "factures"},
        {"cle": "a", "types": [TYPE], "options": {"type_impose": "contrat"}},
        {"cle": "a", "priorite": 10},
        {"cle": "a", "options": {"modele": "../../etc/passwd"}},
    ],
)
def test_demande_refusee(corps: dict[str, Any]) -> None:
    with pytest.raises(ValidationError):
        Demande.model_validate(corps)


def test_le_client_ignore_un_champ_nouveau() -> None:
    corps = {"id": "a", "etat": "en_attente", "cree_le": "2026-12-25T12:00:00Z", "nouveau": 1}
    assert Traitement.model_validate(corps).id == "a"


def test_les_codes_de_kalan_sont_gardes() -> None:
    assert {c.value for c in CodeErreur} <= {c.value for c in Code}


def test_statut_de_chaque_erreur() -> None:
    refus = ErreurService(Code.FILE_PLEINE, "Trop de documents en attente").probleme("c-1")
    assert (refus.status, refus.reessayable, refus.correlation) == (429, True, "c-1")
    assert ErreurService(Code.FICHIER_PROTEGE, "x").probleme().status == 422
    assert ErreurService("CODE_D_UNE_VERSION_FUTURE", "x").probleme().status == 500
    assert set(STATUTS.values()) == {401, 404, 409, 410, 413, 415, 429, 500, 503}
