"""Place de la valeur autour du libellé, et zone de recherche."""

import pytest
from pydantic import ValidationError
from test_analyse import champ, page

from kalan.controle.regles import controler
from kalan.extraction.proposition import proposer
from kalan.extraction.regles import SANS_LIBELLE, ExtracteurRegles, libelles_utiles
from kalan.modeles import Champ, Page
from kalan.types import ChampAttendu, Script, TypeAttendu

FACTURE = page(
    "FR0001     Numéro",
    "Total     300,00     Remise     20,00",
    "24/12/2026",
    "Émise le",
    "Livrée le",
    "25/12/2026",
)


def lire(voulu: ChampAttendu, *pages: Page) -> Champ:
    attendu = TypeAttendu(code="essai", nom="Essai", champs=[voulu])
    return ExtracteurRegles().extraire(pages or [FACTURE], attendu)[0]


def regler(genre: str, *libelles: str, **reglages: object) -> ChampAttendu:
    return ChampAttendu.model_validate({**champ("essai", genre, *libelles), **reglages})


def autour(texte: str, ou: Page = FACTURE) -> tuple[float, float, float, float]:
    mot = next(m for m in ou.mots if m.texte == texte)
    g, h, d, b = mot.position
    return max(0, g - 0.001), max(0, h - 0.001), min(1, d + 0.001), min(1, b + 0.001)


@pytest.mark.parametrize(
    ("genre", "libelle", "cote", "valeur"),
    [
        ("numero", "Numéro", "gauche", "FR0001"),
        ("montant", "Remise", "gauche", "300.00"),
        ("montant", "Remise", "auto", "20.00"),
        ("montant", "Total", "gauche", None),
        ("date", "Émise le", "dessus", "2026-12-24"),
        ("date", "Livrée le", "dessous", "2026-12-25"),
        ("montant", "Total", "dessous", None),
    ],
)
def test_place_autour_du_libelle(genre: str, libelle: str, cote: str, valeur: str | None) -> None:
    lu = lire(regler(genre, libelle, cote=cote))
    assert lu.valeur == valeur
    assert (lu.raison is None) == (valeur is not None)


def test_un_libelle_a_droite_est_propose() -> None:
    choisi = [m.id for m in FACTURE.mots if m.texte == "FR0001"]
    lu = proposer([FACTURE], choisi)
    assert lu is not None
    assert (lu.libelle, lu.cote) == ("Numéro", "gauche")


def test_la_zone_ecarte_une_valeur_ailleurs() -> None:
    zone = autour("300,00")
    assert lire(regler("montant", "Total", zone=zone)).valeur == "300.00"
    assert lire(regler("montant", "Remise", zone=zone)).valeur is None


def test_la_zone_seule_donne_la_valeur() -> None:
    lu = lire(regler("montant", zone=autour("300,00")))
    assert (lu.valeur, lu.raison) == ("300.00", None)
    assert lu.score is not None
    assert lu.score < 0.9, "Moins sûr qu'un libellé : une personne confirme les premiers"
    sans = lire(regler("montant", "Libellé absent", zone=autour("300,00")))
    assert (sans.valeur, sans.raison) == ("300.00", SANS_LIBELLE)


def test_deux_valeurs_dans_la_zone_laissent_un_doute() -> None:
    lu = lire(regler("montant", zone=(0, 0, 1, 1)))
    assert lu.raison is not None


def test_une_adresse_sur_plusieurs_lignes() -> None:
    adresse = page("Awa Essai", "12 rue des Essais", "Autre")
    haut = [m for m in adresse.mots if m.texte != "Autre"]
    zone = (0.0, 0.0, 1.0, max(m.position[3] for m in haut))
    assert lire(regler("texte", zone=zone), adresse).valeur == "Awa Essai 12 rue des Essais"


@pytest.mark.parametrize(
    ("ou", "valeur"), [("premiere", "10.00"), ("derniere", "30.00"), ("toutes", "10.00")]
)
def test_page_de_recherche(ou: str, valeur: str) -> None:
    pages = [
        page(f"Total     {montant}").model_copy(update={"numero": rang})
        for rang, montant in enumerate(("10,00", "20,00", "30,00"), 1)
    ]
    lu = lire(regler("montant", "Total", page=ou), *pages)
    assert lu.valeur == valeur
    assert (lu.raison is None) == (ou != "toutes")


def test_zone_vide_refusee() -> None:
    with pytest.raises(ValidationError, match="zone de recherche est vide"):
        ChampAttendu(cle="essai", nom="Essai", zone=(0.5, 0.1, 0.5, 0.2))


def test_libelle_a_montrer_sur_la_page() -> None:
    attendu = TypeAttendu(code="essai", nom="Essai", champs=[regler("montant", "Total", "Remise")])
    mots = libelles_utiles([FACTURE], attendu)["essai"]
    assert [m.texte for m in FACTURE.mots if m.id in mots] == ["Total"]


def test_un_script_signale_son_champ() -> None:
    refus = "const valider = () => ({ ok: false, message: 'Non' })"
    regle = Script(nom="Essai", code=refus, champ="essai")
    attendu = TypeAttendu(code="t", nom="T", champs=[regler("texte")], controles=[regle])
    assert controler(attendu, {"essai": "A"}).controles[0].champs == ["essai"]
