"""Tracé automatique des champs, et les quatre dernières techniques du tracé intelligent."""

import re

import pytest
from test_analyse import page
from test_placement import DEUX, NOUVELLE, TYPE, UN, facture, montrer

from kalan.extraction.auto import detecter, motif_commun, regler
from kalan.extraction.memoire import Exemple
from kalan.extraction.regles import ExtracteurRegles
from kalan.placement import alignement, contexte, relations
from kalan.placement.feuille import Feuille
from kalan.placement.signes import Chaine

TROIS = montrer(*facture("FA-2026-0147", "21/03/2026", 900, "Table  900,00"))


def test_tous_les_champs_sont_regles_puis_lus_sur_un_autre_document() -> None:
    reglages = regler(TYPE.champs, [UN, DEUX])
    # Dans le premier exemple, le montant HT montré est celui de la ligne « Papier ».
    assert [(r.champ.cle, r.justes, r.essais) for r in reglages] == [
        (c.cle, 1 if c.cle == "ht" else 2, 2) for c in TYPE.champs
    ]
    assert all(r.methode for r in reglages)
    regle = TYPE.model_copy(update={"champs": [r.champ for r in reglages]})
    lus = {c.cle: c.valeur for c in ExtracteurRegles().extraire([NOUVELLE], regle)}
    assert lus == {
        "numero": "FA-2026-0147",
        "date": "2026-03-21",
        "ht": "900.00",
        "tva": "180.00",
        "ttc": "1080.00",
    }


def test_un_seul_exemple_ne_mesure_rien() -> None:
    (numero, *_) = regler(TYPE.champs, [UN])
    assert numero.methode
    assert (numero.justes, numero.essais) == (0, 0)


def test_un_champ_introuvable_garde_ses_reglages() -> None:
    muettes = [page("111111", "222222", "333333"), page("444444", "555555", "666666")]
    exemples = [Exemple([p], {"numero": [p.mots[i].id]}) for i, p in enumerate(muettes)]
    (numero,) = regler(TYPE.champs[:1], exemples)
    assert numero.champ == TYPE.champs[0]
    assert (numero.methode, numero.justes, numero.essais) == ("", 0, 2)


@pytest.mark.parametrize(
    ("valeurs", "motif"),
    [
        (["FA-2026-0001", "FA-2026-12"], r"[A-Z]{2}\-\d{4}\-\d{2,4}"),
        (["1234567 A"], r"\d{7}\ [A-Z]"),
        (["FA-1", "1"], ""),
        (["Alpha"], ""),
    ],
)
def test_forme_commune(valeurs: list[str], motif: str) -> None:
    assert motif_commun(valeurs) == motif
    if motif:
        assert all(re.fullmatch(motif, v) for v in valeurs)


def test_les_champs_d_un_document_sont_detectes() -> None:
    trouves = {d.nom: d.proposition.valeur for d in detecter(NOUVELLE_SEULE)}
    assert trouves["Facture numero"] == "FA-2026-0147"
    assert trouves["Date emission"] == "2026-03-21"
    assert trouves["Total ttc"] == "1080.00"
    montre = [m.id for m in NOUVELLE.mots if m.texte == "FA-2026-0147"]
    assert "Facture numero" not in {d.nom for d in detecter(NOUVELLE_SEULE, montre)}


NOUVELLE_SEULE = [NOUVELLE]


def _place(exemple: Exemple, cle: str) -> tuple[Feuille, object]:
    feuille = Feuille(exemple.pages)
    return feuille, feuille.montree(exemple.places[cle])


def test_l_alignement_saute_les_lignes_ajoutees() -> None:
    avant, apres = Feuille(UN.pages), Feuille([NOUVELLE])
    attendus = alignement.positions(avant, apres)
    ordre = apres.ordre_de_lecture
    for texte in ("totalttc", "merci"):
        ici = next(i for i, m in enumerate(avant.morceaux) if m.compact.startswith(texte))
        assert apres.morceaux[ordre[round(attendus[ici])]].compact.startswith(texte)


def test_la_suite_de_signes_prefere_la_meme_ecriture() -> None:
    chaine = Chaine(["FA-2026-0001", "FA-2026-0002"])
    assert chaine.noter("FA-2026-0147") > chaine.noter("BC-77") > chaine.noter("papier")


def test_un_mot_rare_du_contexte_compte_plus() -> None:
    vus = [{"gauche total": 1.0, "dessus echeance": 1.0}, {"gauche total": 1.0}]
    notes = contexte.comparer(vus, [{"dessus echeance": 1.0}])
    assert notes[0] > notes[1] == 0


def test_les_autres_champs_corrigent_une_place_seule() -> None:
    feuille = Feuille(UN.pages)
    places = {c: p for c, mots in UN.places.items() if (p := feuille.montree(mots))}
    ailleurs = feuille.morceaux[0]
    possibles = {
        "ht": [(places["ht"], 0.0)],
        "ttc": [(places["ttc"], 0.0)],
        "tva": [(ailleurs, 1.0), (places["tva"], 0.0)],
    }
    avis = relations.accorder(possibles, [places])
    assert avis["tva"][1] == 0 > avis["tva"][0]
    seul = relations.accorder({"tva": possibles["tva"]}, [places])
    assert seul["tva"][0] == 0


def test_deux_valeurs_aussi_probables_restent_un_doute() -> None:
    from kalan.placement import _partager

    feuille = Feuille(UN.pages)
    un, deux, *_ = feuille.places["montant"][-3:]
    assert _partager("ht", {"ht": un}, {un: 0.98, deux: 0.96}) < 0.6
    assert _partager("ht", {"ht": un}, {un: 0.98, deux: 0.1}) == 0.98
    assert _partager("ht", {"ht": un, "ttc": deux}, {un: 0.98, deux: 0.96}) == 0.98
