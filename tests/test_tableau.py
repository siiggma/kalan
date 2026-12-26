"""Lignes d'un tableau. Toutes les valeurs sont fictives."""

from kalan import chaine
from kalan.extraction import tableau
from kalan.modeles import Document, Mot, Page, Tableau

ENTETE = [("Désignation", 8), ("Qté", 50), ("Unité", 56), ("P.U.", 66), ("HT", 70), ("Montant", 88)]
VIS = [("Vis", 8), ("inox", 12), ("12", 51), ("lot", 56), ("2,50", 66), ("€", 70), ("30,00", 88)]
CLOU = [("Clou", 8), ("3", 51), ("boîte", 56), ("1,00", 66), ("€", 70), ("3,00", 88)]
TOTAL = [("Total", 66), ("HT", 72), ("33,00", 88)]
type Rangee = list[tuple[str, float]]


def _page(*rangees: Rangee, pente: float = 0.0, pas: float = 0.03, numero: int = 1) -> Page:
    mots = []
    for i, rangee in enumerate(rangees):
        for texte, x in rangee:
            gauche = x / 100
            haut = 0.2 + i * pas + pente * gauche
            place = (gauche, haut, gauche + 0.008 * len(texte), haut + 0.012)
            mots.append(Mot(id=f"p{numero}m{len(mots)}", texte=texte, position=place, score=0.9))
    # L'ordre de lecture d'une photo penchée : du haut vers le bas.
    if pente:
        mots.sort(key=lambda m: m.position[1])
    return Page(numero=numero, largeur=595, hauteur=842, mots=mots)


def _textes(trouve: Tableau) -> list[list[str]]:
    return [[c.texte for c in ligne] for ligne in trouve.lignes]


def test_lignes_et_colonnes() -> None:
    (trouve,) = tableau.chercher([_page(ENTETE, VIS, CLOU, TOTAL)])
    assert [c.role for c in trouve.colonnes] == [
        "designation",
        "quantite",
        "unite",
        "prix_unitaire",
        "montant",
    ]
    assert trouve.colonnes[3].titre == "P.U. HT"
    assert _textes(trouve) == [
        ["Vis inox", "12", "lot", "2,50 €", "30,00"],
        ["Clou", "3", "boîte", "1,00 €", "3,00"],
    ]


def test_chaque_cellule_garde_sa_place_et_son_score() -> None:
    (trouve,) = tableau.chercher([_page(ENTETE, VIS)])
    cellule = trouve.lignes[0][0]
    assert cellule.position is not None
    assert cellule.position[0] == 0.08
    assert cellule.score == 0.9


def test_cellule_vide_jamais_inventee() -> None:
    sans_quantite = [m for m in CLOU if m[0] != "3"]
    (trouve,) = tableau.chercher([_page(ENTETE, VIS, sans_quantite)])
    vide = trouve.lignes[1][1]
    assert (vide.texte, vide.position, vide.score) == ("", None, None)


def test_libelle_sur_deux_lignes() -> None:
    (trouve,) = tableau.chercher([_page(ENTETE, VIS, [("tête", 8), ("plate", 13)], CLOU)])
    assert [ligne[0] for ligne in _textes(trouve)] == ["Vis inox tête plate", "Clou"]


def test_photo_penchee() -> None:
    """Les deux bouts d'une ligne sont plus écartés que deux lignes voisines."""
    droite = tableau.chercher([_page(ENTETE, VIS, CLOU, TOTAL)])
    penchee = tableau.chercher([_page(ENTETE, VIS, CLOU, TOTAL, pente=0.04)])
    assert _textes(penchee[0]) == _textes(droite[0])


def test_le_total_n_est_pas_une_ligne() -> None:
    (trouve,) = tableau.chercher([_page(ENTETE, VIS, TOTAL, CLOU)])
    assert len(trouve.lignes) == 1


def test_sans_entete_rien_n_est_devine() -> None:
    assert tableau.chercher([_page(VIS, CLOU, TOTAL), _page([], numero=2)]) == []


def test_un_tableau_par_page() -> None:
    trouves = tableau.chercher([_page(ENTETE, VIS), _page(ENTETE, CLOU, numero=2)])
    assert [t.page for t in trouves] == [1, 2]


def test_rendus_avec_le_document_meme_sans_type() -> None:
    document = Document(document="essai", pages=[_page(ENTETE, VIS)])
    lu = chaine.extraire(document, [])
    assert lu.tableaux[0].lignes[0][4].texte == "30,00"
