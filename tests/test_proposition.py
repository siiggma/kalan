"""Un document d'exemple donne le genre et le libellé d'un champ."""

import pytest
from test_analyse import champ, page

from kalan.extraction.memoire import Exemple, completer
from kalan.extraction.proposition import deviner, proposer
from kalan.extraction.regles import isoler
from kalan.modeles import Champ, Document
from kalan.types import TypeAttendu
from kalan.valeurs import GenreChamp

FACTURE = page(
    "SOCIETE ESSAI",
    "Facture n°FR0001 du 24/12/2026",
    "Référence de la facture acquittée : FR0001",
    "Total HT     10,00 €",
    "Total TTC     12,00 €",
    "Reste à payer     12,00 €",
    "Contrat             Client",
    "C-77                100001",
)


def choisir(*textes: str, rang: int = 0) -> list[str]:
    return [[m.id for m in FACTURE.mots if m.texte == t][rang] for t in textes]


@pytest.mark.parametrize(
    ("mots", "rang", "genre", "valeur", "libelle"),
    [
        (("FR0001",), 0, "numero", "FR0001", "Référence de la facture acquittée"),
        (("n°FR0001",), 0, "numero", "FR0001", "Facture n°"),
        (("24/12/2026",), 0, "date", "2026-12-24", None),
        (("12,00",), 0, "montant", "12.00", "Total TTC"),
        (("12,00",), 1, "montant", "12.00", "Reste à payer"),
        (("10,00", "€"), 0, "montant", "10.00", "Total HT"),
        (("100001",), 0, "numero", "100001", "Client"),
        (("SOCIETE", "ESSAI"), 0, "texte", "SOCIETE ESSAI", None),
    ],
)
def test_genre_et_libelle(
    mots: tuple[str, ...], rang: int, genre: str, valeur: str, libelle: str | None
) -> None:
    lu = proposer([FACTURE], choisir(*mots, rang=rang))
    assert lu is not None
    assert (lu.genre, lu.valeur, lu.libelle) == (genre, valeur, libelle)


def test_le_genre_choisi_par_la_personne_est_garde() -> None:
    lu = proposer([FACTURE], choisir("12,00"), GenreChamp.TEXTE)
    assert lu is not None
    assert (lu.genre, lu.valeur) == ("texte", "12,00")


@pytest.mark.parametrize(
    ("ligne", "genre", "valeur", "libelle", "gardes"),
    [
        ("Total HT : 200,17 €", "montant", "200.17", "Total HT", "200,17 €"),
        ("Net a payer 1 250,00", "montant", "1250.00", "Net a payer", "1 250,00"),
        ("Nom : Awa Essai", "texte", "Awa Essai", "Nom", "Awa Essai"),
        ("Lot 12 rue", "texte", "Lot 12 rue", None, "Lot 12 rue"),
    ],
)
def test_un_cadre_qui_contient_le_libelle(
    ligne: str, genre: str, valeur: str, libelle: str | None, gardes: str
) -> None:
    lue = page(ligne)
    lu = proposer([lue], [m.id for m in lue.mots])
    assert lu is not None
    assert (lu.genre, lu.valeur, lu.libelle) == (genre, valeur, libelle)
    assert " ".join(m.texte for m in lue.mots if m.id in lu.mots) == gardes


@pytest.mark.parametrize(
    ("ligne", "clic", "entier", "valeur"),
    [
        ("Solde final : 1 250,00", "250,00", True, "1250.00"),
        ("Solde final : 1 250,00", "1", True, "1250.00"),
        ("Solde final : 1 250,00", "250,00", False, "250.00"),
        ("Reçu le 24 décembre 2026", "décembre", True, "2026-12-24"),
    ],
)
def test_un_clic_prend_toute_la_valeur(ligne: str, clic: str, entier: bool, valeur: str) -> None:
    lue = page(ligne)
    lu = proposer([lue], [m.id for m in lue.mots if m.texte == clic], entier=entier)
    assert lu is not None
    assert lu.valeur == valeur


def test_un_texte_a_droite_sert_de_libelle() -> None:
    lue = page("300,00     Remise")
    lu = proposer([lue], [lue.mots[0].id])
    assert lu is not None
    assert (lu.libelle, lu.cote, lu.voisin) == ("Remise", "gauche", "Remise")


def test_mot_inconnu() -> None:
    assert proposer([FACTURE], ["absent"]) is None


@pytest.mark.parametrize(
    ("texte", "genre"),
    [
        ("1 500 000 FCFA", "montant"),
        ("1 234,56 €", "montant"),
        ("100001", "numero"),
        ("CC00001/1", "numero"),
        ("Awa Essai", "texte"),
        ("12 rue des Essais", "texte"),
    ],
)
def test_deviner(texte: str, genre: str) -> None:
    assert deviner(texte, "fr") == genre


@pytest.mark.parametrize("texte", ["12,00 €", "12,00€", "12,00 EUR", "€ 12,00", "12,00"])
def test_monnaie_retiree(texte: str) -> None:
    assert isoler(GenreChamp.MONTANT, texte) == "12,00"


def test_deux_montants_ne_sont_pas_departages() -> None:
    assert isoler(GenreChamp.MONTANT, "10,00 € 12,00 €") == "10,00 € 12,00 €"


def test_la_memoire_lit_un_montant_avec_sa_monnaie() -> None:
    attendu = TypeAttendu(code="f", nom="F", champs=[champ("ttc", "montant", "Introuvable")])
    exemple = Exemple([FACTURE], {"ttc": choisir("12,00") + choisir("€", rang=1)})
    vide = Champ(cle="ttc", texte_lu=None, valeur=None, origine="recuperation", modele="regles")
    lu = completer(Document(document="x", pages=[FACTURE], champs=[vide]), attendu, [exemple])
    assert lu.champs[0].valeur == "12.00"
