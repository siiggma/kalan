"""Valeur sous son libellé, même éloignée, et valeur lue dans un cadre qui suit la page."""

from collections.abc import Sequence

import pytest

from kalan.extraction.regles import DEPASSE, PLUSIEURS, ExtracteurRegles
from kalan.extraction.reperes import ANCRE_ABSENTE, ANCRE_DE_SECOURS
from kalan.modeles import Champ, Mot, Page
from kalan.types import ChampAttendu, TypeAttendu

LARGEUR, HAUTEUR = 595, 842


def page(*textes: tuple[float, float, str]) -> Page:
    """Chaque texte est placé en points, depuis le haut et la gauche."""
    mots = []
    for x, y, texte in textes:
        for mot in texte.split():
            fin = x + len(mot) * 5.5
            place = (x / LARGEUR, y / HAUTEUR, fin / LARGEUR, (y + 10) / HAUTEUR)
            mots.append(Mot(id=f"p1m{len(mots) + 1}", texte=mot, position=place, score=None))
            x = fin + 3
    return Page(numero=1, largeur=LARGEUR, hauteur=HAUTEUR, source="texte", mots=mots)


def lire(*pages: Page, **reglages: object) -> Champ:
    champ = ChampAttendu.model_validate({"cle": "essai", "nom": "Essai", **reglages})
    attendu = TypeAttendu(code="essai", nom="Essai", champs=[champ])
    return ExtracteurRegles().extraire(pages, attendu)[0]


@pytest.mark.parametrize(
    "textes",
    [
        [(400, 100, "Total"), (445, 116, "90,00")],
        [(400, 100, "Total"), (400, 160, "90,00")],
        [(400, 100, "Total"), (400, 116, "en euros"), (400, 132, "90,00")],
        [(400, 100, "Total"), (400, 116, "en euros"), (400, 132, "toutes"), (400, 148, "90,00")],
    ],
    ids=["decalee", "loin", "une ligne entre", "deux lignes entre"],
)
def test_en_dessous_la_valeur_peut_etre_eloignee(
    textes: Sequence[tuple[float, float, str]],
) -> None:
    lu = lire(page(*textes), genre="montant", libelles=["Total"], cote="dessous")
    assert (lu.valeur, lu.raison) == ("90.00", None)
    # Moins sûre que juste en dessous : une personne la confirme.
    assert lu.score is not None and lu.score < 0.9
    auto = lire(page(*textes), genre="montant", libelles=["Total"])
    assert auto.valeur is None


def test_au_dessus_la_valeur_peut_etre_eloignee() -> None:
    ici = page((50, 100, "100001"), (50, 116, "a rappeler"), (50, 160, "Client"))
    assert lire(ici, genre="numero", libelles=["Client"], cote="dessus").valeur == "100001"


def test_la_valeur_d_une_autre_colonne_n_est_pas_prise() -> None:
    ici = page((50, 100, "Client"), (105, 100, "Commande"), (110, 116, "100002"))
    assert lire(ici, genre="numero", libelles=["Client"], cote="dessous").valeur is None


def test_trop_loin_n_est_plus_en_dessous() -> None:
    ici = page((400, 100, "Total"), (400, 700, "90,00"))
    assert lire(ici, genre="montant", libelles=["Total"], cote="dessous").valeur is None


def cadre(*secours: str) -> dict[str, object]:
    """Le nom est en haut à gauche, sans libellé. Trois textes peuvent guider le cadre."""
    places = {"FACTURE": (300, 40), "Adresse": (50, 80), "Conditions": (50, 700)}

    def ancre(texte: str) -> dict[str, object]:
        ((x, y),) = [places[texte]]
        return {"texte": texte, "position": page((x, y, texte)).mots[0].position}

    zone = (45 / LARGEUR, 35 / HAUTEUR, 180 / LARGEUR, 55 / HAUTEUR)
    return {"zone": zone, "ancre": ancre("FACTURE"), "secours": [ancre(t) for t in secours]}


def test_le_cadre_suit_son_repere() -> None:
    ici = page((50, 100, "Alpha Essai"), (300, 100, "FACTURE"))
    lu = lire(ici, **cadre())
    assert (lu.valeur, lu.raison) == ("Alpha Essai", None)


def test_un_repere_de_secours_laisse_un_doute() -> None:
    ici = page((50, 100, "Alpha Essai"), (50, 140, "Adresse"))
    lu = lire(ici, **cadre("Adresse"))
    assert (lu.valeur, lu.raison) == ("Alpha Essai", ANCRE_DE_SECOURS)


def test_deux_reperes_de_secours_d_accord_suffisent() -> None:
    ici = page((50, 100, "Alpha Essai"), (50, 140, "Adresse"), (50, 760, "Conditions"))
    lu = lire(ici, **cadre("Adresse", "Conditions"))
    assert (lu.valeur, lu.raison) == ("Alpha Essai", None)
    ailleurs = page((50, 100, "Alpha Essai"), (50, 140, "Adresse"), (50, 600, "Conditions"))
    assert lire(ailleurs, **cadre("Adresse", "Conditions")).raison == ANCRE_DE_SECOURS


def test_sans_aucun_repere_le_cadre_reste_a_sa_place() -> None:
    lu = lire(page((50, 40, "Alpha Essai")), **cadre("Adresse"))
    assert (lu.valeur, lu.raison) == ("Alpha Essai", ANCRE_ABSENTE)


def test_la_page_du_repere_passe_avant_les_autres() -> None:
    premiere = page((50, 40, "Alpha Essai"), (300, 40, "FACTURE"))
    seconde = page((50, 40, "Suite du document")).model_copy(update={"numero": 2})
    lu = lire(premiere, seconde, **cadre())
    assert (lu.valeur, lu.raison) == ("Alpha Essai", None)
    sans = {**cadre(), "ancre": None}
    assert lire(premiere, seconde, **sans).raison == PLUSIEURS
    assert lire(premiere, seconde, **sans, page="premiere").raison is None


def test_un_cadre_vide_ne_donne_rien() -> None:
    lu = lire(page((300, 40, "FACTURE")), **cadre())
    assert lu.valeur is None and lu.raison


def test_un_nom_plus_long_que_le_cadre_est_a_confirmer() -> None:
    ici = page((50, 40, "Alpha Essai Distribution et Services"), (300, 40, "FACTURE"))
    lu = lire(ici, **cadre())
    assert lu.valeur is not None and lu.raison == DEPASSE


def test_un_cadre_attache_au_libelle_ecarte_les_autres_valeurs() -> None:
    """« Dans ce rectangle, juste sous Client » : le cadre descend avec le libellé."""
    depart = page((50, 100, "Client"), (50, 116, "100001"))
    boite = depart.mots[1].position
    reglages = {
        "genre": "numero",
        "libelles": ["Client"],
        "cote": "dessous",
        "zone": (boite[0] - 0.01, boite[1] - 0.004, boite[2] + 0.01, boite[3] + 0.004),
        "ancre": {"texte": "Client", "position": depart.mots[0].position},
    }
    plus_bas = page((50, 300, "Client"), (50, 316, "100002"), (50, 360, "100003"))
    assert lire(plus_bas, **reglages).valeur == "100002"
    ailleurs = page((50, 300, "Client"), (50, 360, "100003"))
    assert lire(ailleurs, **reglages).valeur is None
