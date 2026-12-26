"""Traits, espaces blancs, codes-barres, paragraphes, groupes et repères qui sont des champs."""

import cv2
import numpy as np
import pytest
from pydantic import ValidationError
from test_analyse import page
from test_zone import lire, regler

from kalan import Kalan
from kalan.extraction.regles import PLUSIEURS, SANS_REPONSE
from kalan.extraction.reperes import blancs, dans_l_ordre
from kalan.lecture import dessins
from kalan.modeles import CodeBarres, Mot, Page, Trait
from kalan.types import ChampAttendu, Repere

ADRESSE = page(
    "Fournisseur Alpha",
    "",
    "",
    "Client Exemple",
    "12 rue du Port",
    "Abidjan",
    "",
    "",
    "Solde 1 250,00",
    "Reste 250,00",
)


def _mot(texte: str, x: float, y: float, rang: int) -> Mot:
    place = (x, y, x + 0.01 * len(texte), y + 0.012)
    return Mot(id=f"p1m{rang}", texte=texte, position=place, score=0.95)


def _page(*mots: tuple[str, float, float], **plus: object) -> Page:
    lus = [_mot(t, x, y, i) for i, (t, x, y) in enumerate(mots, 1)]
    return Page.model_validate({"numero": 1, "largeur": 595, "hauteur": 842, "mots": lus, **plus})


def test_un_paragraphe_rend_toutes_ses_lignes() -> None:
    cherche = {"sorte": "paragraphe", "mini": 3, "maxi": 4}
    lu = lire(regler("texte", recherches=[cherche]), ADRESSE)
    assert lu.valeur == "Client Exemple 12 rue du Port Abidjan"
    assert lu.raison is None


def test_un_paragraphe_se_choisit_par_son_texte() -> None:
    cherche = {"sorte": "paragraphe", "mini": 1, "maxi": 9, "contient": "Port"}
    assert "Abidjan" in (lire(regler("texte", recherches=[cherche]), ADRESSE).valeur or "")
    absent = {**cherche, "contient": "Bamako"}
    assert lire(regler("texte", recherches=[absent]), ADRESSE).raison == SANS_REPONSE


def test_un_paragraphe_aligne_a_droite() -> None:
    ici = _page(("AAAA", 0.5, 0.1), ("BB", 0.52, 0.115), ("CCC", 0.51, 0.13))
    droite = {"sorte": "paragraphe", "alignement": "droite"}
    assert lire(regler("texte", recherches=[droite]), ici).valeur == "AAAA BB CCC"
    gauche = {"sorte": "paragraphe", "alignement": "gauche"}
    assert lire(regler("texte", recherches=[gauche]), ici).valeur is None


CODES = [
    CodeBarres(id="p1c1", texte="100001", sorte="Code128", position=(0.1, 0.1, 0.4, 0.15)),
    CodeBarres(
        id="p1c2", texte="https://exemple.test/42", sorte="QRCode", matrice=True,
        position=(0.7, 0.1, 0.8, 0.17),
    ),
]  # fmt: skip


def test_un_code_barres_donne_la_valeur() -> None:
    ici = _page(("Facture", 0.1, 0.3), codes=CODES)
    lu = lire(regler("numero", recherches=[{"sorte": "code_barres", "genre": "lineaire"}]), ici)
    assert (lu.valeur, lu.mots, lu.raison) == ("100001", ["p1c1"], None)
    forme = [{"sorte": "code_barres", "motif": r"\d{6}"}]
    assert lire(regler("numero", recherches=forme), ici).valeur == "100001"
    tous = [{"sorte": "code_barres"}]
    assert lire(regler("texte", recherches=tous), ici).raison == PLUSIEURS


def test_sous_un_trait() -> None:
    mots = [("250,00", 0.7, 0.4), ("1250,00", 0.7, 0.6)]
    trait = Trait(sens="horizontal", position=(0.1, 0.5, 0.9, 0.501))
    ici = _page(*mots, traits=[trait])
    recherche = [{"sorte": "montant"}]
    sous = [{"sorte": "trait", "cote": "dessous", "taille": 50}]
    assert lire(regler("montant", recherches=recherche), ici).raison == PLUSIEURS
    lu = lire(regler("montant", recherches=recherche, reperes=sous), ici)
    assert (lu.valeur, lu.raison) == ("1250.00", None)
    trop_long = [{**sous[0], "taille": 300, "presence": "obligatoire"}]
    assert lire(regler("montant", recherches=recherche, reperes=trop_long), ici).valeur is None


def test_sous_un_espace_blanc() -> None:
    ici = _page(("10,00", 0.1, 0.1), ("20,00", 0.1, 0.12), ("30,00", 0.1, 0.4))
    assert [round(b[1], 3) for b in blancs(ici, "horizontal", 50)] == [0.132]
    assert blancs(ici, "horizontal", 100) == []
    sous = [{"sorte": "blanc", "cote": "dessous", "taille": 50}]
    lu = lire(regler("montant", recherches=[{"sorte": "montant"}], reperes=sous), ici)
    assert (lu.valeur, lu.raison) == ("30.00", None)


def test_un_groupe_reunit_des_elements_proches() -> None:
    ici = _page(
        ("24/12/2026", 0.1, 0.1), ("100001", 0.3, 0.1),
        ("25/12/2026", 0.1, 0.8), ("999999", 0.7, 0.4),
    )  # fmt: skip
    groupe = {
        "sorte": "groupe",
        "elements": [{"sorte": "date"}, {"sorte": "signes", "mini": 6, "maxi": 6}],
        "garde": 2,
        "distance": 40,
    }
    lu = lire(regler("numero", recherches=[groupe]), ici)
    assert (lu.valeur, lu.raison) == ("100001", None)
    premier = {**groupe, "garde": 1}
    assert lire(regler("date", recherches=[premier]), ici).valeur == "2026-12-24"
    with pytest.raises(ValidationError, match="n'existe pas"):
        regler("numero", recherches=[{**groupe, "garde": 3}])


def test_une_partie_exclue_de_la_page() -> None:
    ici = _page(("10,00", 0.1, 0.1), ("20,00", 0.1, 0.9))
    champ = regler("montant", recherches=[{"sorte": "montant"}], exclusions=[(0, 0.85, 1, 1)])
    lu = lire(champ, ici)
    assert (lu.valeur, lu.raison) == ("10.00", None)


def test_un_autre_champ_sert_de_repere() -> None:
    from kalan.extraction.regles import ExtracteurRegles
    from kalan.types import TypeAttendu

    ici = _page(
        ("Client", 0.1, 0.1), ("100001", 0.2, 0.1), ("24/12/2026", 0.2, 0.05),
        ("25/12/2026", 0.2, 0.15),
    )  # fmt: skip
    sous = Repere(sorte="champ", champ="client", cote="dessous")
    date = ChampAttendu(
        cle="date", nom="Date", genre="date", reperes=[sous], recherches=[{"sorte": "date"}]
    )
    client = ChampAttendu(cle="client", nom="Client", genre="numero", libelles=["Client"])
    lus = ExtracteurRegles().extraire([ici], TypeAttendu(code="t", nom="T", champs=[date, client]))
    assert [(c.cle, c.valeur, c.raison) for c in lus] == [
        ("date", "2026-12-25", None),
        ("client", "100001", None),
    ]
    en_rond = client.model_copy(update={"reperes": [Repere(sorte="champ", champ="date")]})
    assert len(dans_l_ordre([date, en_rond])) == 2


def test_un_repere_incomplet_est_refuse() -> None:
    with pytest.raises(ValidationError, match="texte du repère"):
        Repere()
    with pytest.raises(ValidationError, match="Choisir le champ"):
        Repere(sorte="champ")


def _dessin() -> np.ndarray:
    import zxingcpp

    image = np.full((1600, 1200, 3), 255, np.uint8)
    cv2.line(image, (100, 900), (1100, 900), (0, 0, 0), 3)
    cv2.line(image, (600, 950), (600, 1400), (0, 0, 0), 3)
    formats = zxingcpp.BarcodeFormat
    for texte, genre, x, y, tourne in (
        ("100001", formats.Code128, 100, 100, False),
        ("5901234123457", formats.EAN13, 700, 100, True),
        ("CLIENT 100001", formats.QRCode, 100, 500, False),
    ):
        code = np.array(zxingcpp.create_barcode(texte, genre).to_image(scale=3))
        code = np.rot90(code) if tourne else code
        h, w = code.shape[:2]
        image[y : y + h, x : x + w] = code[..., None]
    return image


def test_les_codes_et_les_traits_sont_lus_sur_l_image() -> None:
    image = _dessin()
    lus = {c.texte: c for c in dessins.codes(image, 1)}
    assert set(lus) == {"100001", "5901234123457", "CLIENT 100001"}
    assert [lus[t].matrice for t in ("100001", "CLIENT 100001")] == [False, True]
    assert [lus[t].vertical for t in ("100001", "5901234123457")] == [False, True]
    longs = [t for t in dessins.traits(image) if t.position[1] > 0.55]
    assert {t.sens for t in longs} == {"horizontal", "vertical"}


def test_kalan_les_rend_avec_la_page(tmp_path) -> None:  # type: ignore[no-untyped-def]
    fichier = tmp_path / "codes.png"
    image = _dessin()
    cv2.putText(image, "Facture 42", (100, 1500), cv2.FONT_HERSHEY_SIMPLEX, 2, (0, 0, 0), 4)
    cv2.imwrite(str(fichier), image)
    lue = Kalan().lire(fichier).pages[0]
    assert "100001" in {c.texte for c in lue.codes}
    assert lue.traits
