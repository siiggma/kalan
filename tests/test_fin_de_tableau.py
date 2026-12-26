"""Ce qui est imprimé sous un tableau n'y entre pas. Toutes les valeurs sont fictives."""

import pytest
from test_suite_de_tableau import _lire, _raisons, _valeurs
from test_tableau import CLOU, ENTETE, TOTAL, VIS, Rangee, _page, _textes

from kalan.extraction import tableau

REGLEMENT = [("Mode", 5), ("de", 9), ("règlement", 11), (":", 19), ("Chèque", 21)]
CONDITIONS = [("Conditions", 5), (":", 14), ("Paiement", 16), ("comptant", 24)]
TOTAL_HT = [("Total", 60), ("HT", 65), ("33,00", 88)]
TVA = [("TVA", 60), ("18", 64), ("%", 67), ("5,94", 88)]
CAPITAL = [("SOCIÉTÉ", 5), ("au", 13), ("capital", 16), ("de", 23), ("5", 50), ("000", 66)]


@pytest.mark.parametrize(
    "dessous",
    [
        [[*REGLEMENT, *TOTAL_HT], [*CONDITIONS, *TVA]],
        [REGLEMENT, TOTAL_HT, TVA],
        [CONDITIONS, TOTAL_HT],
        [[("Banque", 5), *TOTAL_HT], TVA],
        [CAPITAL],
        [[("Spécimen", 5), ("Page", 80), ("1/2", 88)]],
    ],
)
def test_le_bas_de_la_facture_n_entre_pas(dessous: list[Rangee]) -> None:
    page = _page(ENTETE, VIS, CLOU, *dessous)
    assert [ligne[0] for ligne in _valeurs(_lire(page))] == ["Vis inox", "Clou"]
    (trouve,) = tableau.chercher([page])
    assert [ligne[0] for ligne in _textes(trouve)] == ["Vis inox", "Clou"]


def test_un_article_nomme_total_reste_une_ligne() -> None:
    huile = [("A1", 5), ("Total", 30), ("Quartz", 36), ("2", 51), ("9,00", 66), ("18,00", 88)]
    (trouve,) = tableau.chercher([_page(ENTETE, VIS, huile, TOTAL)])
    assert len(trouve.lignes) == 2


def test_le_mode_de_reglement_au_bas_de_chaque_page_ne_termine_pas_le_tableau() -> None:
    lu = _lire(_page(ENTETE, VIS, REGLEMENT), _page(CLOU, TOTAL, numero=2))
    assert [ligne[0] for ligne in _valeurs(lu)] == ["Vis inox", "Clou"]
    assert _raisons(lu) == {None}


def test_l_en_tete_de_la_page_suivante_n_est_pas_une_ligne() -> None:
    suite = [("Facture", 8), ("F-12", 50), ("du", 66), ("13/05/2026", 70), ("(suite)", 88)]
    assert len(_valeurs(_lire(_page(ENTETE, VIS), _page(suite, TOTAL, numero=2)))) == 1


def test_un_texte_eloigne_n_est_pas_la_suite_d_un_libelle() -> None:
    page = _page(ENTETE, VIS, [("Merci", 8)], pas=0.045)
    assert [ligne[0] for ligne in _valeurs(_lire(page))] == ["Vis inox"]


def test_un_nombre_dans_un_libelle_reste_dans_le_libelle() -> None:
    boite = [("Vis", 8), ("boîte", 11.4), ("de", 15.8), ("50", 17.8), ("4", 51), ("30,00", 88)]
    entete = [("Désignation", 8), ("Unité", 24), ("Qté", 50), ("Montant", 88)]
    (trouve,) = tableau.chercher([_page(entete, [*boite[:4], ("lot", 24), *boite[4:]])])
    assert _textes(trouve) == [["Vis boîte de 50", "lot", "4", "30,00"]]
