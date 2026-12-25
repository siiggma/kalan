"""Montants trouvés par le calcul, quand aucun libellé n'est connu."""

import pytest
from test_analyse import champ, page

from kalan import analyse
from kalan.extraction.calcul import AUTRE_VALEUR, completer
from kalan.modeles import Champ, Document
from kalan.types import TypeAttendu


def attendu(*taux: str, ttc: str = "Total TTC") -> TypeAttendu:
    calcul = {"regle": "calcul", "plus": ["ht", "tva"], "total": "ttc", "taux": list(taux)}
    champs = [champ("ht", "montant"), champ("tva", "montant"), champ("ttc", "montant", ttc)]
    donnees = {"code": "f", "nom": "F", "titres": ["Facture"], "champs": champs}
    return TypeAttendu.model_validate(donnees | {"controles": [calcul]})


def lire(type_: TypeAttendu, *lignes: str) -> dict[str, Champ]:
    lu = analyse.analyser(Document(document="x", pages=[page(*lignes)]), [type_])
    return {c.cle: c for c in completer(lu, type_).champs}


FACTURE = (
    "FACTURE 1234",
    "Papier     60,00 €",
    "Encre     40,00 €",
    "Base imposable     100,00 €",
    "Taxe     20,00 €",
    "Somme due     120,00 €",
)


def test_montants_sans_libelle_connu() -> None:
    lus = lire(attendu("20", "10", "5.5"), *FACTURE)
    assert {k: c.valeur for k, c in lus.items()} == {
        "ht": "100.00",
        "tva": "20.00",
        "ttc": "120.00",
    }
    assert {c.modele for c in lus.values()} == {"calcul"}
    assert all(c.raison is None and c.mots for c in lus.values())


def test_francs_sans_centimes() -> None:
    lignes = ("FACTURE", "Net     1 000 005 FCFA", "Taxe     180 001 FCFA", "Dû     1 180 006 FCFA")
    assert lire(attendu("18"), *lignes)["ttc"].valeur == "1180006"


@pytest.mark.parametrize(
    ("taux", "lignes"),
    [
        # Sans taux réglé, rien n'est cherché. Un autre taux ne suffit pas.
        ((), FACTURE),
        (("18",), FACTURE),
        # Deux réponses possibles : aucune n'est choisie.
        (("20",), (*FACTURE, "Option     10,00", "Taxe     2,00", "Soit     12,00")),
    ],
)
def test_rien_n_est_invente(taux: tuple[str, ...], lignes: tuple[str, ...]) -> None:
    assert all(c.valeur is None for c in lire(attendu(*taux), *lignes).values())


def test_un_libelle_contraire_demande_une_personne() -> None:
    lignes = (*FACTURE, "Acompte     50,00 €", "Reste à payer     70,00 €")
    ttc = lire(attendu("20", ttc="Reste à payer"), *lignes)["ttc"]
    assert (ttc.valeur, ttc.raison) == ("70.00", AUTRE_VALEUR)


DEUX_TAUX = ("FACTURE", "Total HT     300,00", "Total TTC     350,00")


def deux_taux(*lignes: str) -> dict[str, Champ]:
    type_ = attendu("20", "10")
    type_.champs[0].libelles, type_.champs[1].libelles = ["Total HT"], ["TVA"]
    return lire(type_, *DEUX_TAUX, *lignes)


@pytest.mark.parametrize(
    "lignes",
    [
        ("TVA 20 % : 40,00", "TVA 10 % : 10,00"),
        ("T.V.A. 20,00 %     200,00     40,00", "T.V.A. 10,00 %     100,00     10,00"),
    ],
)
def test_somme_de_deux_tva(lignes: tuple[str, ...]) -> None:
    lus = deux_taux(*lignes)
    assert (lus["tva"].valeur, lus["tva"].raison) == ("50.00", None)
    assert lus["tva"].texte_lu == "40,00 + 10,00"
    assert len(lus["tva"].mots) == 2


@pytest.mark.parametrize(
    "lignes",
    [("TVA 20 % : 40,00", "TVA 10 % : 11,00"), ("TVA 20 % : 40,00", "TVA 18 % : 10,00")],
)
def test_une_somme_qui_ne_tombe_pas_juste_n_est_pas_prise(lignes: tuple[str, ...]) -> None:
    lus = deux_taux(*lignes)
    assert lus["tva"].valeur != "50.00"
    assert lus["tva"].raison is not None


def test_la_base_n_est_pas_la_taxe() -> None:
    """« TVA 20 % sur 200,00 » : la taxe est le dernier montant, même après une autre colonne."""
    lus = deux_taux(
        "Mode : virement                    TVA 20 % sur 200,00      40,00",
        "TVA 10 % sur 100   10,00",
    )
    assert (lus["tva"].valeur, lus["tva"].raison) == ("50.00", None)
