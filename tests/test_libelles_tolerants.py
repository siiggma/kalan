"""Libellés imprimés un peu autrement que réglés. Toutes les valeurs sont fictives."""

import pytest
from test_analyse import page
from test_zone import lire, regler

from kalan.texte import occurrences


@pytest.mark.parametrize(
    ("imprime", "regle"),
    [
        ("Numéro de facture", "Numéro facture"),
        ("Numéro facture", "Numéro de la facture"),
        ("No facture", "N° de facture"),
        ("NuméroFacture", "Numéro facture"),
        ("Numéro fac ture", "Numéro facture"),
    ],
)
def test_un_petit_mot_ou_une_espace_ne_cache_pas_le_libelle(imprime: str, regle: str) -> None:
    lu = lire(regler("numero", regle), page(f"{imprime} : FA-0042"))
    assert (lu.valeur, lu.raison) == ("FA-0042", None)
    exact = lire(regler("numero", regle, exactitude="exacte"), page(f"{imprime} : FA-0042"))
    assert exact.valeur is None


def test_un_mot_utile_en_plus_demande_un_reglage_large() -> None:
    ici = page("Total général net 100,00")
    assert lire(regler("montant", "Total net"), ici).valeur is None
    ici = page("Montant total net 100,00")
    assert lire(regler("montant", "Montant net"), ici).valeur is None
    lu = lire(regler("montant", "Montant net", exactitude="large"), ici)
    assert lu.valeur == "100.00"
    assert (lu.score or 0) < 0.9


@pytest.mark.parametrize(
    ("ligne", "libelle"),
    [
        ("total tva 20,00", "total ht"),
        ("facture de", "facture"),
        ("la date du jour", "date de facture"),
        ("total\tht", "totalht"),
    ],
)
def test_un_autre_texte_ne_devient_pas_ce_libelle(ligne: str, libelle: str) -> None:
    trouves = [ligne[a:b] for a, b, _ in occurrences(ligne, libelle)]
    assert trouves in ([], ["facture"])


def test_un_libelle_exact_garde_sa_place() -> None:
    assert list(occurrences("date de facture", "date de facture")) == [(0, 15, True)]


def test_un_libelle_sur_deux_lignes() -> None:
    dessous = page("Date de          Client", "facturation", "24/12/2026")
    en_face = page("Date de          24/12/2026", "facturation")
    a_droite = page("Date de", "facturation          24/12/2026")
    for ici in (dessous, en_face, a_droite):
        lu = lire(regler("date", "Date de facturation"), ici)
        assert (lu.valeur, lu.raison) == ("2026-12-24", None)
    exact = regler("date", "Date de facturation", exactitude="exacte")
    assert lire(exact, a_droite).valeur is None


def test_deux_lignes_loin_l_une_de_l_autre_ne_font_pas_un_libelle() -> None:
    ici = page("Date de          Bon", "Livraison          facturation 24/12/2026")
    assert lire(regler("date", "Date de facturation"), ici).valeur is None
