"""Libellés proposés à partir des documents qu'une personne a corrigés."""

from test_analyse import page
from test_zone import regler

from kalan.extraction.appris import LibelleAppris, chercher
from kalan.extraction.memoire import Exemple
from kalan.modeles import Page

TOTAL = regler("montant", "Total TTC")


def montrer(ici: Page, valeur: str) -> Exemple:
    return Exemple([ici], {"essai": [next(m.id for m in ici.mots if m.texte == valeur)]})


A = montrer(page("Facture", "Somme due : 120,00"), "120,00")
B = montrer(page("Facture", "Remise : 5,00", "Somme due : 80,00"), "80,00")
CONNU = montrer(page("Facture", "Total TTC : 50,00"), "50,00")


def test_un_libelle_vu_deux_fois_est_propose() -> None:
    assert chercher([TOTAL], [A, CONNU, B]) == [LibelleAppris("essai", "Somme due", [0, 2])]


def test_un_libelle_vu_une_fois_n_est_pas_propose() -> None:
    assert chercher([TOTAL], [A, CONNU]) == []


def test_un_libelle_connu_n_est_pas_propose() -> None:
    voulu = regler("montant", "Total TTC", "Somme due")
    assert chercher([voulu], [A, B]) == []


def test_un_libelle_qui_abime_un_autre_document_n_est_pas_propose() -> None:
    temoin = montrer(page("Somme due : 10,00", "Solde : 50,00"), "50,00")
    assert chercher([TOTAL], [A, B], [CONNU])
    assert chercher([TOTAL], [A, B], [temoin]) == []


def test_ni_manuscrit_ni_champ_sans_libelle() -> None:
    muet = regler("montant", zone=(0, 0, 1, 1))
    main = regler("montant", "Total TTC", manuscrit=True)
    assert chercher([muet, main], [A, B]) == []
