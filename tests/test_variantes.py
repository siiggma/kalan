"""Variantes d'un type et tableaux réglés."""

from decimal import Decimal

import pytest
from pydantic import ValidationError
from test_analyse import page
from test_tableau import CLOU, ENTETE, TOTAL, VIS, _page
from test_zone import regler

from kalan import chaine
from kalan.classement import variantes
from kalan.modeles import Document, Page
from kalan.types import CalculLigne, SommeColonne, TableauAttendu, TypeAttendu, VarianteAttendue

ALPHA = page("Société Alpha", "CC 1234567 A", "Solde 10,00", "Reste 20,00")
BETA = page("Société Beta", "CC 7654321 B", "Solde 10,00", "Reste 20,00")
SOLDE, RESTE = regler("montant", "Solde"), regler("montant", "Reste")


def _type(*reperes: list[str]) -> TypeAttendu:
    return TypeAttendu(
        code="facture",
        nom="Facture",
        champs=[SOLDE],
        variantes=[
            VarianteAttendue(code=f"v{i}", nom=f"V{i}", reperes=r, champs=[RESTE])
            for i, r in enumerate(reperes, 1)
        ],
    )


def _lire(ici: Page, attendu: TypeAttendu, **aides: object) -> Document:
    document = Document(document="x", pages=[ici])
    return chaine.analyser(document, [attendu], "facture", aides=chaine.Aides(**aides))  # type: ignore[arg-type]


def test_une_variante_ne_change_rien_aux_autres_fournisseurs() -> None:
    attendu = _type(["1234567 A", "Alpha"])
    alpha, beta = _lire(ALPHA, attendu), _lire(BETA, attendu)
    assert alpha.type and (alpha.type.variante, alpha.champs[0].valeur) == ("v1", "20.00")
    assert beta.type and (beta.type.variante, beta.champs[0].valeur) == (None, "10.00")
    assert beta.champs == _lire(BETA, _type()).champs


def test_tous_les_reperes_sont_exiges_et_un_numero_est_exact() -> None:
    assert variantes.choisir([ALPHA], _type(["1234567 A", "Gamma"])) == (None, None)
    assert variantes.choisir([ALPHA], _type(["1234568 A"])) == (None, None)
    colle = page("CC1234567A")
    assert variantes.choisir([colle], _type(["CC 1234567 A"]))[0] is not None


def test_deux_variantes_possibles_sont_un_doute() -> None:
    lu = _lire(ALPHA, _type(["Alpha"], ["1234567 A"]))
    assert lu.type and lu.type.variante is None
    assert lu.champs[0].valeur == "10.00"
    assert lu.avertissements == [variantes.PLUSIEURS]


def test_les_exemples_d_une_variante_servent_seulement_a_elle() -> None:
    demandes: list[str] = []

    def exemples(code: str) -> list[object]:
        demandes.append(code)
        return []

    _lire(BETA, _type(["Alpha"]), exemples=exemples)
    assert demandes == ["facture"]
    _lire(ALPHA, _type(["Alpha"]), exemples=exemples)
    assert demandes == ["facture", "facture", "v1"]


LIGNES = TableauAttendu.model_validate(
    {
        "cle": "lignes",
        "nom": "Lignes",
        "colonnes": [
            {"cle": "article", "nom": "Article", "titres": ["Désignation"]},
            {"cle": "quantite", "nom": "Quantité", "genre": "numero", "titres": ["Qté"]},
            {"cle": "prix", "nom": "Prix", "genre": "montant", "titres": ["P.U.", "Prix"]},
            {"cle": "montant", "nom": "Montant", "genre": "montant"},
        ],
    }
)
PRODUIT = CalculLigne(tableau="lignes", facteurs=["quantite", "prix"], total="montant")
SOMME = SommeColonne(tableau="lignes", colonne="montant", total="montant_ht")


def _avec_lignes(*regles: object, **plus: object) -> TypeAttendu:
    total = regler("montant", "Total HT").model_copy(update={"cle": "montant_ht", "nom": "HT"})
    return TypeAttendu(
        code="facture", nom="Facture", champs=[total], tableaux=[LIGNES], controles=list(regles),  # type: ignore[arg-type]
    )  # fmt: skip


def test_les_lignes_sont_lues_et_controlees() -> None:
    lu = _lire(_page(ENTETE, VIS, CLOU, TOTAL), _avec_lignes(PRODUIT, SOMME))
    lignes = next(t for t in lu.tableaux if t.cle == "lignes")
    assert [[c.valeur for c in ligne] for ligne in lignes.lignes] == [
        ["Vis inox", "12", "2.50", "30.00"],
        ["Clou", "3", "1.00", "3.00"],
    ]
    assert lu.controles == []


def test_un_calcul_faux_dit_sa_ligne() -> None:
    faux = [*CLOU[:-1], ("4,00", 88)]
    lu = _lire(_page(ENTETE, VIS, faux, TOTAL), _avec_lignes(PRODUIT, SOMME))
    assert [c.message for c in lu.controles] == [
        "Lignes, ligne 2 : le calcul donne un écart de -1",
        "HT : la somme des lignes donne un écart de 1",
    ]


def test_un_tableau_continue_sur_la_page_suivante() -> None:
    document = Document(
        document="x", pages=[_page(ENTETE, VIS), _page(ENTETE, CLOU, TOTAL, numero=2)]
    )
    lu = chaine.extraire(document, [_avec_lignes()], "facture")
    assert len(next(t for t in lu.tableaux if t.cle == "lignes").lignes) == 2


def test_un_tableau_obligatoire_absent_est_signale() -> None:
    exige = LIGNES.model_copy(update={"obligatoire": True})
    attendu = _avec_lignes().model_copy(update={"tableaux": [exige]})
    assert "Lignes : aucune ligne lue" in [c.message for c in _lire(ALPHA, attendu).controles]


def test_un_groupe_repete_sans_titres() -> None:
    ici = page(
        "Bon 100001", "du 24/12/2026", "10,00", "Bon 100002", "du 25/12/2026", "20,00",
        "Total 30,00",
    )  # fmt: skip
    groupe = TableauAttendu.model_validate(
        {
            "cle": "bons",
            "nom": "Bons",
            "lecture": "groupe",
            "colonnes": [
                {"cle": "bon", "nom": "Bon", "genre": "numero",
                 "recherche": {"sorte": "motif", "motif": r"\d{6}"}},
                {"cle": "jour", "nom": "Jour", "genre": "date", "recherche": {"sorte": "date"}},
                {"cle": "prix", "nom": "Prix", "genre": "montant",
                 "recherche": {"sorte": "montant", "decimales": 2}},
            ],
        }
    )  # fmt: skip
    attendu = _avec_lignes().model_copy(update={"tableaux": [groupe]})
    trouve = next(t for t in _lire(ici, attendu).tableaux if t.cle == "bons")
    assert [[c.valeur for c in ligne] for ligne in trouve.lignes] == [
        ["100001", "2026-12-24", "10.00"],
        ["100002", "2026-12-25", "20.00"],
    ]
    assert Decimal(trouve.lignes[0][2].valeur or 0) == 10


def test_un_groupe_repete_a_besoin_de_son_premier_element() -> None:
    with pytest.raises(ValidationError, match="premier élément"):
        TableauAttendu.model_validate(
            {"cle": "a", "nom": "A", "lecture": "groupe", "colonnes": [{"cle": "b", "nom": "B"}]}
        )
