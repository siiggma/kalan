"""Tracé intelligent : une valeur est retrouvée d'après des exemples montrés par une personne."""

import itertools
import random

import pytest
from test_analyse import champ, page

from kalan import analyse, placement
from kalan.extraction.memoire import Exemple
from kalan.modeles import Champ, Document, Page
from kalan.placement import pile
from kalan.placement.affectation import affecter
from kalan.placement.feuille import Feuille
from kalan.placement.notes import NOMS
from kalan.types import TypeAttendu

TYPE = TypeAttendu.model_validate(
    {
        "code": "facture",
        "nom": "Facture",
        "champs": [
            champ("numero", "numero"),
            champ("date", "date"),
            champ("ht", "montant"),
            champ("tva", "montant"),
            champ("ttc", "montant"),
        ],
        "controles": [
            {"regle": "calcul", "plus": ["ht", "tva"], "total": "ttc", "tolerance": "0.01"}
        ],
    }
)


def facture(numero: str, date: str, ht: int, *articles: str) -> tuple[Page, dict[str, str]]:
    tva = ht // 5
    valeurs = {
        "numero": numero,
        "date": date,
        "ht": f"{ht},00",
        "tva": f"{tva},00",
        "ttc": f"{ht + tva},00",
    }
    lue = page(
        "SOCIETE ESSAI",
        f"Facture numero     {numero}",
        f"Date emission      {date}",
        "Designation        Prix",
        *articles,
        f"Total HT           {ht},00",
        f"Montant TVA        {tva},00",
        f"Total TTC          {ht + tva},00",
        "Merci de votre confiance",
    )
    return lue, valeurs


def montrer(lue: Page, valeurs: dict[str, str]) -> Exemple:
    places = {c: [next(m.id for m in lue.mots if m.texte == v)] for c, v in valeurs.items()}
    return Exemple([lue], places)


UN = montrer(*facture("FA-2026-0001", "03/01/2026", 100, "Papier             100,00"))
DEUX = montrer(
    *facture("FA-2026-0002", "14/02/2026", 350, "Encre              150,00", "Lampe  200,00")
)
NOUVELLE, ATTENDU = facture(
    "FA-2026-0147",
    "21/03/2026",
    900,
    "Table              400,00",
    "Chaise             300,00",
    "Bureau             200,00",
)


def completer(lue: Page, *exemples: Exemple) -> dict[str, Champ]:
    document = analyse.analyser(Document(document="x", pages=[lue]), [TYPE], "facture")
    return {c.cle: c for c in placement.completer(document, TYPE, exemples).champs}


def textes(lue: Page, champs: dict[str, Champ]) -> dict[str, str]:
    lus = {m.id: m.texte for m in lue.mots}
    return {cle: " ".join(lus[m] for m in c.mots) for cle, c in champs.items()}


def test_les_places_sont_retrouvees_quand_le_tableau_grandit() -> None:
    champs = completer(NOUVELLE, UN, DEUX)
    assert textes(NOUVELLE, champs) == ATTENDU


def test_un_seul_exemple_demande_une_confirmation() -> None:
    champs = completer(NOUVELLE, UN)
    trouves = [c for c in champs.values() if c.modele == placement.NOM]
    assert trouves
    assert all(c.raison for c in trouves)


def test_un_repere_mal_lu_est_retrouve() -> None:
    mots = [
        m.model_copy(update={"texte": {"Total": "Tota1", "emission": "emissi0n"}.get(m.texte)})
        if m.texte in ("Total", "emission")
        else m
        for m in NOUVELLE.mots
    ]
    abimee = NOUVELLE.model_copy(update={"mots": mots})
    assert textes(abimee, completer(abimee, UN, DEUX)) == ATTENDU


def test_sans_exemple_ni_ressemblance_rien_n_est_invente() -> None:
    assert not any(c.modele == placement.NOM for c in completer(NOUVELLE).values())
    lettre = page("Bonjour", "Voici notre courrier", "Cordialement")
    assert all(c.valeur is None for c in completer(lettre, UN, DEUX).values())


def test_deux_champs_ne_prennent_pas_la_meme_place() -> None:
    choix = placement.choisir([NOUVELLE], [UN, DEUX], TYPE)
    mots = [c.place.mots for c in choix.values()]
    assert len(set(mots)) == len(mots) == 5


@pytest.mark.parametrize("graine", range(20))
def test_affectation_la_moins_chere(graine: int) -> None:
    tirage = random.Random(graine)
    lignes, colonnes = tirage.randint(1, 4), tirage.randint(4, 6)
    couts = [[tirage.uniform(-5, 5) for _ in range(colonnes)] for _ in range(lignes)]
    choisies = affecter(couts)
    assert len(set(choisies)) == lignes
    obtenu = sum(couts[i][j] for i, j in enumerate(choisies))
    meilleur = min(
        sum(couts[i][j] for i, j in enumerate(p))
        for p in itertools.permutations(range(colonnes), lignes)
    )
    assert obtenu == pytest.approx(meilleur)


def test_modele_livre() -> None:
    modele = pile.livree()
    _, justes = modele.noter([[0.0] * len(NOMS)])
    assert 0 <= justes[0] <= 1


def test_un_grand_blanc_separe_deux_morceaux() -> None:
    assert [m.texte for m in Feuille([page("Total HT           12,00")]).morceaux] == [
        "Total HT",
        "12,00",
    ]
