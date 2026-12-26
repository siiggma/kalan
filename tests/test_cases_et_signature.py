"""Cases à cocher et signature, lues sur l'image. Toujours confirmées par une personne."""

import fabrique
import numpy as np
import pytest
from PIL import Image, ImageDraw, ImageFont
from test_analyse import page
from test_zone import lire, regler

from kalan import Kalan, analyse
from kalan.controle.doutes import chercher
from kalan.extraction import images
from kalan.extraction.regles import PLUSIEURS
from kalan.lecture import dessins
from kalan.modeles import Case, Document, Page
from kalan.types import ChampAttendu, TypeAttendu

LISTE = {"options": ["Salarié", "Non salarié", "Retraité"], "recherches": [{"sorte": "case"}]}


def cocher(ici: Page, *cases: tuple[str, int, bool | None, str]) -> Page:
    """Texte, rang de ce texte sur la page, état, et côté où dessiner la case."""
    dessinees = []
    for texte, rang, cochee, cote in cases:
        g, h, d, b = [m for m in ici.mots if m.texte == texte][rang].position
        x = g - 0.03 if cote == "gauche" else d + 0.01
        dessinees.append(Case(cochee=cochee, position=(x, h, x + 0.02, b)))
    return ici.model_copy(update={"cases": dessinees, "dessins_lus": True})


SITUATION = page("     Salarié", "     Non salarié", "     Retraité")


@pytest.mark.parametrize(
    ("etats", "valeur", "raison"),
    [
        ((False, True, False), "Non salarié", images.CASE_LUE),
        ((True, False, False), "Salarié", images.CASE_LUE),
        ((False, False, False), None, images.AUCUNE_COCHEE),
        ((False, None, False), None, images.CASE_DOUTEUSE),
    ],
)
def test_une_liste_prend_l_option_cochee(
    etats: tuple[bool | None, ...], valeur: str | None, raison: str
) -> None:
    a, b, c = etats
    ici = cocher(
        SITUATION,
        ("Salarié", 0, a, "gauche"),
        ("Non", 0, b, "gauche"),
        ("Retraité", 0, c, "gauche"),
    )
    lu = lire(regler("liste", **LISTE), ici)
    assert (lu.valeur, lu.raison) == (valeur, raison)


def test_deux_options_cochees_laissent_un_doute() -> None:
    ici = cocher(SITUATION, ("Salarié", 0, True, "gauche"), ("Retraité", 0, True, "gauche"))
    lu = lire(regler("liste", **LISTE), ici)
    assert lu.raison == PLUSIEURS


def test_sans_case_ou_sans_image_rien_n_est_invente() -> None:
    vide = SITUATION.model_copy(update={"dessins_lus": True})
    lu = lire(regler("liste", **LISTE), vide)
    assert (lu.valeur, lu.raison) == (None, images.SANS_CASE)
    lu = lire(regler("liste", **LISTE), SITUATION)
    assert (lu.valeur, lu.raison) == (None, images.SANS_IMAGE)


@pytest.mark.parametrize(("coche", "valeur"), [(True, "oui"), (False, "non")])
def test_une_seule_case_pres_du_libelle(coche: bool, valeur: str) -> None:
    ici = cocher(page("     J'accepte les conditions"), ("J'accepte", 0, coche, "gauche"))
    voulu = regler("oui_non", "J'accepte les conditions", recherches=[{"sorte": "case"}])
    assert lire(voulu, ici).valeur == valeur


@pytest.mark.parametrize("cote", ["gauche", "droite"])
def test_oui_et_non_pour_chaque_question(cote: str) -> None:
    ici = cocher(
        page("Marié ?          Oui          Non", "Propriétaire ?   Oui          Non"),
        ("Oui", 0, True, cote),
        ("Non", 0, False, cote),
        ("Oui", 1, False, cote),
        ("Non", 1, True, cote),
    )
    voulus = [
        regler("oui_non", t, recherches=[{"sorte": "case"}]) for t in ("Marié", "Propriétaire")
    ]
    assert [lire(v, ici).valeur for v in voulus] == ["oui", "non"]


def _signer(ici: Page, *places: tuple[float, float, float, float]) -> Page:
    return ici.model_copy(update={"encres": list(places), "dessins_lus": True})


def _signature(**reglages: object) -> ChampAttendu:
    return regler("oui_non", recherches=[{"sorte": "signature"}], **reglages)


CONTRAT = page("Contrat", "Signature du client")


def test_une_signature_dans_la_zone() -> None:
    voulu = _signature(zone=(0.5, 0.5, 1, 1))
    dedans, dehors, petit = (0.6, 0.7, 0.8, 0.75), (0.1, 0.1, 0.3, 0.15), (0.6, 0.7, 0.61, 0.71)
    assert lire(voulu, _signer(CONTRAT, dedans)).valeur == "oui"
    absent = lire(voulu, _signer(CONTRAT, dehors, petit))
    assert (absent.valeur, absent.raison) == ("non", images.SIGNATURE)
    lu = lire(voulu, _signer(CONTRAT), _signer(page("Suite", numero=2), dedans))
    assert (lu.valeur, lu.raison) == ("oui", images.SIGNATURE)


def test_une_signature_sous_un_repere() -> None:
    repere = {"sorte": "texte", "texte": "Signature du client", "cote": "dessous"}
    voulu = _signature(reperes=[repere])
    _, _, _, bas = CONTRAT.mots[-1].position
    assert lire(voulu, _signer(CONTRAT, (0.2, bas + 0.03, 0.4, bas + 0.06))).valeur == "oui"
    assert lire(voulu, _signer(CONTRAT, (0.2, 0.001, 0.4, 0.004))).valeur == "non"


def test_une_signature_demande_une_place_et_une_image() -> None:
    assert lire(_signature(), _signer(CONTRAT)).raison == images.SANS_PLACE
    lu = lire(_signature(zone=(0, 0, 1, 1)), CONTRAT)
    assert (lu.valeur, lu.raison) == (None, images.SANS_IMAGE)


@pytest.mark.parametrize("obligatoire", [True, False])
def test_une_lecture_sur_l_image_est_toujours_verifiee(obligatoire: bool) -> None:
    voulu = regler("liste", obligatoire=obligatoire, **LISTE)
    attendu = TypeAttendu(code="essai", nom="Essai", champs=[voulu], seuil=0)
    for coche in (True, False):
        ici = cocher(SITUATION, ("Retraité", 0, coche, "gauche"))
        lu = analyse.analyser(Document(document="x", pages=[ici]), [attendu], "essai")
        assert "essai" in [d.champ for d in chercher(lu, attendu)]


def _formulaire() -> tuple[Image.Image, ImageDraw.ImageDraw]:
    image = fabrique.scan(["Situation du client"])
    dessin = ImageDraw.Draw(image)
    police = ImageFont.truetype(str(fabrique.POLICE), 34)
    for i, (texte, coche) in enumerate([("Salarié", False), ("Retraité", True), ("Autre", False)]):
        x, y = 160 + i * 420, 400
        dessin.rectangle((x, y, x + 34, y + 34), outline="black", width=2)
        if coche:
            dessin.line((x + 5, y + 5, x + 29, y + 29), fill="black", width=3)
            dessin.line((x + 29, y + 5, x + 5, y + 29), fill="black", width=3)
        dessin.text((x + 56, y - 4), texte, font=police, fill="black")
    dessin.text((900, 1700), "Signature", font=police, fill="black")
    return image, dessin


def _paraphe(dessin: ImageDraw.ImageDraw) -> None:
    x = np.linspace(0, 6 * np.pi, 200)
    points = [(900 + 18 * v + 30 * np.cos(2 * v), 1850 + 45 * np.sin(2 * v)) for v in x]
    dessin.line(points, fill=(20, 30, 120), width=4)


@pytest.mark.parametrize("angle", [0.0, 0.6])
def test_les_cases_d_une_image(angle: float) -> None:
    image = _formulaire()[0].rotate(angle, fillcolor="white", resample=Image.Resampling.BICUBIC)
    trouvees = dessins.cases(np.asarray(image)[:, :, ::-1].copy())
    ordre = sorted(trouvees, key=lambda c: c.position[0])
    assert [c.cochee for c in ordre] == [False, True, False]


@pytest.mark.parametrize("signe", [True, False])
def test_un_formulaire_lu_de_bout_en_bout(moteur: Kalan, tmp_path: object, signe: bool) -> None:
    image, dessin = _formulaire()
    if signe:
        _paraphe(dessin)
    chemin = f"{tmp_path}/formulaire.png"
    image.save(chemin, dpi=(200, 200))
    ici = moteur.lire(chemin).pages[0]
    options = {"options": ["Salarié", "Retraité", "Autre"], "recherches": [{"sorte": "case"}]}
    assert lire(regler("liste", **options), ici).valeur == "Retraité"
    voulu = _signature(zone=(0.45, 0.74, 1, 0.9))
    assert lire(voulu, ici).valeur == ("oui" if signe else "non")


@pytest.mark.parametrize("cote", [20, 34, 52])
def test_des_petites_et_des_grandes_cases(cote: int) -> None:
    image = Image.new("RGB", (1654, 2339), "white")
    dessin = ImageDraw.Draw(image)
    for x, coche in ((200, True), (600, False)):
        dessin.rectangle((x, 400, x + cote, 400 + cote), outline="black", width=3)
        if coche:
            dessin.line((x + 6, 406, x + cote - 6, 394 + cote), fill="black", width=3)
            dessin.line((x + cote - 6, 406, x + 6, 394 + cote), fill="black", width=3)
    trouvees = sorted(dessins.cases(np.asarray(image).copy()), key=lambda c: c.position[0])
    assert [c.cochee for c in trouvees] == [True, False]
