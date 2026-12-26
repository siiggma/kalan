"""Textes interdits, plage de pages, zones exclues mobiles et groupes incomplets."""

import pytest
from pydantic import ValidationError
from test_analyse import champ, page
from test_zone import autour, lire, regler

from kalan import analyse
from kalan.classement.regles import INTERDIT
from kalan.modeles import Document, Page, TypeReconnu
from kalan.types import ParGroupe, TypeAttendu

FACTURE = TypeAttendu(code="facture", nom="Facture", titres=["Facture"], interdits=["Avoir"])
AVOIR = TypeAttendu(code="avoir", nom="Avoir", titres=["Facture d'avoir"])


def _type(ici: Page, *types: TypeAttendu, impose: str | None = None) -> TypeReconnu:
    lu = analyse.analyser(Document(document="x", pages=[ici]), types, impose).type
    assert lu
    return lu


def test_un_texte_interdit_exclut_le_type() -> None:
    ici = page("Facture d'avoir", "Total 100,00")
    assert _type(ici, FACTURE, AVOIR).valeur == "avoir"
    seul = _type(ici, FACTURE)
    assert (seul.valeur, seul.score, seul.raison) == (None, 0, INTERDIT)
    assert _type(page("Facture", "Total 100,00"), FACTURE, AVOIR).valeur == "facture"


def test_un_texte_interdit_en_bas_de_page_n_exclut_rien() -> None:
    ici = page("Facture", *[f"Ligne {i}" for i in range(10)], "Merci de nous avoir choisis")
    assert _type(ici, FACTURE).valeur == "facture"


def test_un_type_choisi_par_une_personne_n_est_pas_discute() -> None:
    assert _type(page("Facture d'avoir"), FACTURE, impose="facture").valeur == "facture"


PAGES = [page(f"Total {n}0,00", numero=n) for n in range(1, 6)]


@pytest.mark.parametrize(
    ("debut", "fin", "valeurs"),
    [(2, 2, "20.00"), (5, None, "50.00"), (7, 9, None), (1, 1, "10.00")],
)
def test_une_plage_de_pages(debut: int, fin: int | None, valeurs: str | None) -> None:
    voulu = regler("montant", "Total", page="plage", page_debut=debut, page_fin=fin)
    assert lire(voulu, *PAGES).valeur == valeurs


def test_une_plage_a_l_envers_est_refusee() -> None:
    with pytest.raises(ValidationError, match="avant la première"):
        regler("montant", "Total", page="plage", page_debut=4, page_fin=2)


def test_une_zone_exclue_suit_son_repere() -> None:
    avant = page("Bon", "Ancien", "Total 50,00", "Total 80,00")
    apres = page("Bon", "Reçu", "Rayé", "Ancien", "Total 50,00", "Total 80,00")
    zone = (0, 0.12, 1, 0.16)
    fixe = regler("montant", "Total", exclusions=[zone])
    mobile = {"zone": zone, "ancre": {"texte": "Ancien", "position": autour("Ancien", avant)}}
    suivie = regler("montant", "Total", exclusions=[mobile])
    assert lire(fixe, avant).valeur == lire(suivie, avant).valeur == "80.00"
    assert lire(suivie, apres).raison is None
    assert lire(suivie, apres).valeur == "80.00"
    assert lire(fixe, apres).raison is not None
    sans = page("Bon", "Neuf", "Total 50,00")
    assert lire(suivie, sans).valeur == "50.00"


GROUPE = {
    "sorte": "groupe",
    "elements": [
        {"sorte": "motif", "motif": r"BL-\d{4}"},
        {"sorte": "date"},
        {"sorte": "montant"},
    ],
    "garde": 3,
    "distance": 60,
}


def test_un_groupe_incomplet_est_accepte_a_partir_du_nombre_regle() -> None:
    complet, sans_bon = page("BL-0001 24/12/2026 45,00"), page("Bon 24/12/2026 45,00")
    seul = page("Reste 45,00")
    strict = regler("montant", recherches=[GROUPE])
    souple = regler("montant", recherches=[{**GROUPE, "minimum": 2}])
    assert lire(strict, complet).valeur == lire(souple, complet).valeur == "45.00"
    assert (lire(strict, sans_bon).valeur, lire(souple, sans_bon).valeur) == (None, "45.00")
    assert lire(souple, seul).valeur is None


def test_le_nombre_minimal_ne_depasse_pas_le_groupe() -> None:
    with pytest.raises(ValidationError, match="moins d'éléments"):
        ParGroupe.model_validate({**GROUPE, "minimum": 4})


def test_un_ancien_reglage_reste_lisible() -> None:
    ancien = {**champ("total", "montant", "Total"), "exclusions": [[0, 0.5, 1, 1]]}
    lu = TypeAttendu.model_validate({"code": "x", "nom": "X", "champs": [ancien]})
    assert lu.champs[0].exclusions[0].zone == (0, 0.5, 1, 1)
