"""L'émetteur, d'après ses mentions légales. Toutes les sociétés sont fictives."""

import pytest
from test_analyse import champ, page
from test_libre import type_de

from kalan import chaine
from kalan.extraction.mentions import A_CONFIRMER, NOM
from kalan.modeles import Champ, Document
from kalan.types import TypeAttendu

LEGALE = "EXEMPLE BOIS SARL au capital de 1 000 000 FCFA, RCCM CI-1, NCC 0000001 A"
TYPE = type_de(
    champ("fournisseur", "texte", "Fournisseur"),
    champ("ncc_fournisseur", "numero", "NCC", forme=r"\d{7} ?[A-Z]"),
    champ("client", "texte", "Client"),
)


def lire(*lignes: str, attendu: TypeAttendu = TYPE) -> dict[str, Champ]:
    lu = chaine.extraire(Document(document="x", pages=[page(*lignes)]), [attendu], "f")
    return {c.cle: c for c in lu.champs}


def test_le_nom_ecrit_deux_fois_est_sur() -> None:
    lu = lire("EXEMPLE BOIS SARL", "Client : Société Essai", LEGALE)["fournisseur"]
    assert (lu.valeur, lu.modele, lu.raison) == ("EXEMPLE BOIS SARL", NOM, None)


def test_le_nom_ecrit_une_seule_fois_est_a_confirmer() -> None:
    lu = lire("Client : Société Essai", LEGALE)["fournisseur"]
    assert (lu.valeur, lu.raison) == ("EXEMPLE BOIS SARL", A_CONFIRMER)


@pytest.mark.parametrize(
    ("ligne", "nom"),
    [
        ("EXEMPLE, 2 rue du Port, SAS au capital de 5 000 €", "EXEMPLE"),
        ("EXEMPLE BOIS - SARL au capital social de 5 000 €", "EXEMPLE BOIS"),
        ("SAS au capital de 5 000 €", None),
    ],
)
def test_ecritures_de_la_mention(ligne: str, nom: str | None) -> None:
    assert lire("Facture", ligne)["fournisseur"].valeur == nom


def test_le_numero_du_fournisseur_n_est_pas_celui_du_client() -> None:
    lignes = ("EXEMPLE BOIS SARL", "Client : Société Essai", "NCC : 0000002 B", LEGALE)
    lu = lire(*lignes)["ncc_fournisseur"]
    assert (lu.valeur, lu.raison) == ("0000001A", None) or (lu.valeur, lu.raison) == (
        "0000001 A",
        None,
    )


def test_un_libelle_sur_l_emporte() -> None:
    assert lire("Fournisseur : Autre Essai", LEGALE)["fournisseur"].valeur == "Autre Essai"


def test_le_client_ne_vient_pas_des_mentions() -> None:
    assert lire("Facture", LEGALE)["client"].valeur is None
