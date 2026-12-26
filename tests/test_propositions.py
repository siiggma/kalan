"""Variantes proposées après des corrections semblables."""

from test_analyse import page

from kalan.classement.propositions import Proposee, proposer
from kalan.modeles import Page


def _facture(societe: str, numero: str, rang: int) -> list[Page]:
    return [page(societe, f"{numero}, Abidjan", "Facture", f"Date 0{rang}/03/2026")]


ALPHA = [_facture("Société Alpha", "CC 1234567 A", i) for i in range(1, 4)]
BETA = [_facture("Société Beta", "CC 7654321 B", i) for i in range(1, 4)]


def test_un_numero_commun_suffit() -> None:
    assert proposer([*ALPHA, BETA[0]], []) == [Proposee([0, 1, 2], ["CC 1234567 A"])]


def test_trois_documents_au_moins() -> None:
    assert proposer(ALPHA[:2] + BETA[:2], []) == []


def test_un_texte_present_partout_ne_distingue_rien() -> None:
    assert proposer(ALPHA, []) == []
    assert proposer(ALPHA, [BETA[0]]) == [Proposee([0, 1, 2], ["CC 1234567 A"])]


def test_sans_numero_il_faut_deux_textes() -> None:
    def lettre(*textes: str) -> list[Page]:
        return [page(*textes, "Facture")]

    un = [lettre("Garage Central") for _ in range(3)]
    deux = [lettre("Garage Central", "Pneus et freins") for _ in range(3)]
    autre = [lettre("Boutique Nord")]
    assert proposer(un, autre) == []
    assert proposer(deux, autre) == [Proposee([0, 1, 2], ["Garage Central", "Pneus et freins"])]
