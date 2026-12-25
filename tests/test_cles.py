"""Clés de contrôle des IBAN et des SIRET. Tous les numéros sont inventés."""

import pytest
from test_analyse import champ, page
from test_libre import Faux

from kalan import chaine
from kalan.extraction.cles import CLE_FAUSSE, PLUSIEURS, SANS_LIBELLE, iban_juste, siret_juste
from kalan.modeles import Champ, Document
from kalan.types import TypeAttendu

IBAN = "FR76 3000 1007 9412 3456 7890 185"
SERRE = IBAN.replace(" ", "")
SIRET = "100 001 000 00015"


def lire(cle: str, *lignes: str, aides: chaine.Aides | None = None, **autres: object) -> Champ:
    champs = [champ(cle, "numero", cle.upper(), **autres)]
    attendu = TypeAttendu.model_validate({"code": "f", "nom": "F", "champs": champs})
    document = Document(document="x", pages=[page(*lignes)])
    return chaine.analyser(document, [attendu], "f", aides=aides).champs[0]


@pytest.mark.parametrize(
    ("valeur", "juste"),
    [
        (SERRE, True),
        (SERRE[:-1] + "4", False),
        (SERRE[:-1], False),
        ("FR76", False),
        ("", False),
        ("XX" + SERRE[2:], False),
        (SERRE.lower(), False),
    ],
)
def test_cle_d_un_iban(valeur: str, juste: bool) -> None:
    assert iban_juste(valeur) is juste


@pytest.mark.parametrize(
    ("valeur", "juste"),
    [
        ("10000100000015", True),
        ("10000100000016", False),
        ("100", False),
        ("35600000000012", False),
        ("35600000000001", True),
    ],
)
def test_cle_d_un_siret(valeur: str, juste: bool) -> None:
    assert siret_juste(valeur) is juste


@pytest.mark.parametrize(
    "ligne",
    [f"IBAN : {IBAN}", f"IBAN {IBAN} BIC ESSAFRPP", f"IBAN:{SERRE}", f"IBAN      {IBAN}"],
)
def test_un_iban_est_lu_en_entier(ligne: str) -> None:
    lu = lire("iban", ligne)
    assert (lu.valeur, lu.raison) == (SERRE, None)
    assert (lu.score or 0) >= 0.9


def test_un_iban_sans_libelle_est_trouve_par_sa_cle() -> None:
    lu = lire("iban", "Règlement par virement", IBAN)
    assert (lu.valeur, lu.raison, lu.modele) == (SERRE, None, "cle")
    assert len(lu.mots) == 7


def test_deux_iban_sans_libelle_ne_sont_pas_departages() -> None:
    autre = "DE89 3704 0044 0532 0130 00"
    assert lire("iban", IBAN, autre).valeur is None


@pytest.mark.parametrize("lu", ["FR76 3000", IBAN[:-1] + "4"])
def test_une_cle_fausse_demande_une_personne(lu: str) -> None:
    champ_lu = lire("iban", f"IBAN : {lu}")
    assert champ_lu.raison == CLE_FAUSSE
    assert (champ_lu.score or 0) <= 0.5


def test_un_siret_loin_de_son_libelle_reste_a_confirmer() -> None:
    assert lire("siret", f"SIRET : {SIRET}").raison is None
    lu = lire("siret", "Garage Fictif", SIRET)
    assert (lu.valeur, lu.raison) == ("10000100000015", SANS_LIBELLE)


def test_deux_siret_justes_demandent_une_personne() -> None:
    lu = lire("siret", f"SIRET : {SIRET}", "Client 100 002 000 00014")
    assert (lu.valeur, lu.raison) == ("10000100000015", PLUSIEURS)


def test_une_lettre_dans_le_guichet_est_une_erreur_de_lecture() -> None:
    assert not iban_juste("FR5730001B07941234567890185"), "son calcul tombe pourtant juste"


def test_la_forme_reglee_est_respectee() -> None:
    lu = lire("siret", f"SIRET : {SIRET}", forme=r"\d{14}")
    assert (lu.valeur, lu.raison) == ("10000100000015", None)
    assert lire("siret", f"SIRET : {SIRET}", forme=r"\d{9}").valeur is None


def test_la_zone_reglee_est_respectee() -> None:
    assert lire("iban", "Bas", IBAN, zone=(0, 0.5, 1, 1)).valeur is None


def test_un_iban_juste_n_est_pas_discute() -> None:
    faux = Faux(iban=("FA-1", 0.99))
    lu = lire("iban", f"IBAN : {IBAN}", "Pièce FA-1", aides=chaine.Aides(libre=faux))
    assert (lu.valeur, lu.raison) == (SERRE, None)


def test_un_autre_numero_n_est_pas_controle() -> None:
    assert lire("contrat", "CONTRAT : 100").raison is None
