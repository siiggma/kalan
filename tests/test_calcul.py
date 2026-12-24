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
