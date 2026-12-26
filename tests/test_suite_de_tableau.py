"""Tableau réglé qui continue sans ses titres, colonne maîtresse et mots d'exception."""

import pytest
from pydantic import ValidationError
from test_tableau import CLOU, ENTETE, TOTAL, VIS, _page
from test_variantes import LIGNES

from kalan.extraction import lignes_reglees
from kalan.modeles import Page, Tableau
from kalan.types import TableauAttendu

COURRIER = [("Merci", 5), ("de", 12), ("votre", 16), ("confiance", 24)]
PIED = [("Page", 80), ("2", 88)]


def _lire(*pages: Page, **reglages: object) -> Tableau | None:
    voulu = TableauAttendu.model_validate({**LIGNES.model_dump(), **reglages})
    trouves = lignes_reglees.chercher(pages, [voulu])
    return trouves[0] if trouves else None


def _valeurs(lu: Tableau | None) -> list[list[str | None]]:
    return [[c.valeur for c in ligne] for ligne in lu.lignes] if lu else []


def _raisons(lu: Tableau | None) -> set[str | None]:
    return {c.raison for ligne in lu.lignes for c in ligne} if lu else set()


def test_un_tableau_continue_sans_repeter_ses_titres() -> None:
    lu = _lire(_page(ENTETE, VIS), _page(PIED, CLOU, TOTAL, numero=2))
    assert _valeurs(lu) == [["Vis inox", "12", "2.50", "30.00"], ["Clou", "3", "1.00", "3.00"]]
    assert _raisons(lu) == {None}
    assert lu and [ligne[0].page for ligne in lu.lignes] == [1, 2]


def test_un_tableau_termine_ne_continue_pas() -> None:
    assert len(_valeurs(_lire(_page(ENTETE, VIS, TOTAL), _page(CLOU, numero=2)))) == 1


def test_un_report_en_bas_de_page_ne_termine_pas_le_tableau() -> None:
    reporter = [("A", 5), ("reporter", 8), ("30,00", 88)]
    report = [("Report", 5), ("30,00", 88)]
    lu = _lire(_page(ENTETE, VIS, reporter), _page(report, CLOU, TOTAL, numero=2))
    assert len(_valeurs(lu)) == 2


def test_une_page_sans_tableau_n_ajoute_rien() -> None:
    assert len(_valeurs(_lire(_page(ENTETE, VIS), _page(COURRIER, numero=2)))) == 1


def test_des_colonnes_deplacees_laissent_un_doute() -> None:
    decale = [(texte, x + 4) for texte, x in CLOU]
    lu = _lire(_page(ENTETE, VIS), _page(decale, TOTAL, numero=2))
    assert _raisons(lu) == {None, lignes_reglees.SUITE}


def test_un_seul_nombre_ouvre_une_ligne_si_sa_colonne_est_deja_remplie() -> None:
    transport = [("Transport", 5), ("50,00", 88)]
    lu = _lire(_page(ENTETE, VIS, transport, TOTAL))
    assert _valeurs(lu)[1:] == [["Transport", None, None, "50.00"]]


def test_la_colonne_maitresse_ouvre_chaque_ligne() -> None:
    suite = [("Acier", 5), ("zingué", 13)]
    assert len(_valeurs(_lire(_page(ENTETE, VIS, suite, TOTAL)))) == 1
    lu = _lire(_page(ENTETE, VIS, suite, TOTAL), maitresse="article")
    assert [ligne[0] for ligne in _valeurs(lu)] == ["Vis inox", "Acier zingué"]


def test_un_mot_d_exception_n_ouvre_jamais_une_ligne() -> None:
    remise = [("Remise", 5), ("1", 60), ("5,00", 88)]
    assert len(_valeurs(_lire(_page(ENTETE, VIS, remise, TOTAL)))) == 2
    reglages = {"maitresse": "article", "exceptions": ["remise"]}
    assert len(_valeurs(_lire(_page(ENTETE, VIS, remise, TOTAL), **reglages))) == 1


def test_la_colonne_maitresse_doit_exister() -> None:
    with pytest.raises(ValidationError, match="n'existe pas"):
        TableauAttendu.model_validate({**LIGNES.model_dump(), "maitresse": "inconnue"})
