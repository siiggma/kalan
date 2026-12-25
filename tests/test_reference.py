"""Non-régression : les résultats du corpus fictif sont comparés un à un."""

import json
from pathlib import Path

import pytest
from corpus import CAS, REFERENCE, TYPES, lire_tout, resume

from kalan import analyse
from kalan.extraction import calcul
from kalan.modeles import Document


CONNUES = [
    "facture-complete/siret : 100",
    "facture-complete/iban : FR76",
    "facture-scannee/siret : 100",
    "facture-scannee/iban : FR76",
    "facture-deux-pages/siret : 100",
    "facture-deux-pages/iban : FR76",
    "echeance-seule/date : 2027-03-15",
    "iban-coupe/iban : FR76",
]
"""Erreurs connues, à corriger. Cette liste ne doit que diminuer."""


def analyser(lu: Document) -> Document:
    """Le même ordre que dans Colibri Document, sans modèle ni correction."""
    document = analyse.analyser(lu, TYPES)
    attendu = analyse.trouver(TYPES, document.type.valeur if document.type else None)
    return calcul.completer(document, attendu) if attendu else document


@pytest.fixture(scope="module")
def lus(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Document]:
    return lire_tout(tmp_path_factory.mktemp("corpus"))


@pytest.mark.parametrize("nom", CAS)
def test_resultat_inchange(nom: str, lus: dict[str, Document]) -> None:
    attendus = json.loads(Path(REFERENCE).read_text(encoding="utf-8"))
    assert resume(analyser(lus[nom])) == attendus[nom]


def test_aucune_valeur_sure_n_est_fausse(lus: dict[str, Document]) -> None:
    """Une erreur non signalée arriverait telle quelle dans la GED."""
    fausses = []
    for nom, cas in CAS.items():
        for champ in analyser(lus[nom]).champs:
            if champ.valeur and not champ.raison:
                lue = champ.valeur.replace(" ", "")
                if lue != cas.vrai.get(champ.cle, "").replace(" ", ""):
                    fausses.append(f"{nom}/{champ.cle} : {champ.valeur}")
    assert fausses == CONNUES
