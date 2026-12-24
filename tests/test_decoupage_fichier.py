"""Un fichier qui contient plusieurs factures, de longueurs différentes."""

import pytest
from test_analyse import champ, page

from kalan.classement.decoupage import CONTRAIRES, TITRE_SEUL, Debut, chercher
from kalan.modeles import Page
from kalan.types import TypeAttendu

FACTURE = TypeAttendu.model_validate(
    {
        "code": "facture",
        "nom": "Facture",
        "titres": ["Facture"],
        "champs": [champ("numero", "numero", "Facture n°"), champ("ttc", "montant", "Total TTC")],
    }
)
BAS = ["Ligne"] * 20


def couper(*contenus: list[str]) -> list[Debut]:
    pages: list[Page] = [page(*c, numero=n) for n, c in enumerate(contenus, 1)]
    return chercher(pages, [FACTURE], ["numero"])


def debuts(*contenus: list[str]) -> list[int]:
    trouves = couper(*contenus)
    assert all(d.raison is None for d in trouves), trouves
    return [d.page for d in trouves]


def test_factures_d_une_et_de_plusieurs_pages() -> None:
    assert debuts(
        ["Facture n° FA-101", "Total TTC   10,00"],
        ["Facture n° FA-102", *BAS, "Page 1/3"],
        ["Suite des lignes", *BAS, "Page 2/3"],
        ["Total TTC   50,00", *BAS, "Page 3/3"],
        ["Facture n° FA-103"],
        ["Facture n° FA-103", "Total TTC   20,00"],
    ) == [1, 2, 5]


@pytest.mark.parametrize("ecrit", ["Page 1 sur 2", "page : 1 of 2", "1 / 2"])
def test_pagination_ecrite_autrement(ecrit: str) -> None:
    suite = ecrit.replace("1", "2", 1)
    assert debuts([*BAS, ecrit], [*BAS, suite], [*BAS, ecrit], [*BAS, suite]) == [1, 3]


def test_une_page_sans_indice_continue_le_document() -> None:
    assert debuts(["Facture n° FA-1"], ["Conditions de vente"], ["Annexe"]) == [1]


def test_un_titre_seul_est_a_confirmer() -> None:
    assert couper(["Facture"], ["Facture"]) == [Debut(1), Debut(2, TITRE_SEUL)]


def test_indices_contraires() -> None:
    lus = couper(["Facture n° FA-1", *BAS, "Page 1/2"], ["Facture n° FA-2", *BAS, "Page 2/2"])
    assert lus == [Debut(1), Debut(2, CONTRAIRES)]


def test_une_quantite_n_est_pas_une_pagination() -> None:
    milieu = ["Ligne"] * 8
    assert debuts(["Facture n° FA-1"], [*milieu, "Vis   1/2   3,00", *milieu]) == [1]
    assert debuts(["Facture n° FA-1"], ["Livré le 1/2/2026"]) == [1]


def test_fichier_vide() -> None:
    assert chercher([], [FACTURE], ["numero"]) == []
