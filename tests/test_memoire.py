"""Mémoire de présentation : une correction sert aux documents semblables."""

import pytest
from test_analyse import champ, douter, page

from kalan import analyse
from kalan.extraction import memoire
from kalan.extraction.memoire import Exemple
from kalan.modeles import Document, Page
from kalan.types import TypeAttendu

TYPE = TypeAttendu.model_validate(
    {
        "code": "releve",
        "nom": "Relevé",
        "titres": ["Relevé annuel"],
        "champs": [
            champ("contrat", "numero", "Contrat", forme=r"\d{6}"),
            champ("titulaire", "texte", "Titulaire du compte"),
            champ("solde", "montant", "Solde"),
        ],
    }
)


def releve(titulaire: str, contrat: str, solde: str, *lignes: str) -> Page:
    """Le numéro n'a pas de libellé, et le premier « Solde » n'est pas le bon."""
    return page(
        "BANQUE ESSAI Agence centrale",
        "RELEVÉ ANNUEL destiné au client",
        f"Monsieur ou madame {titulaire}",
        f"Votre conseiller                         {contrat}",
        "Solde précédent reporté   10,00",
        *lignes,
        f"Position finale arrêtée ce jour   {solde}",
        "Document édité automatiquement sans signature",
    )


def lire(p: Page) -> Document:
    return analyse.analyser(Document(document="x", pages=[p]), [TYPE])


def corrige(p: Page, **textes: str) -> Exemple:
    """La personne a cliqué sur ces mots."""
    voulus = {cle: set(texte.split()) for cle, texte in textes.items()}
    return Exemple(
        [p], {cle: [m.id for m in p.mots if m.texte in mots] for cle, mots in voulus.items()}
    )


PREMIER = corrige(
    releve("Awa Essai", "100001", "500,00"),
    titulaire="Awa Essai",
    contrat="100001",
    solde="500,00",
)
SECOND = corrige(releve("Koffi Test", "100002", "80,00"), contrat="100002", solde="80,00")


def completer(p: Page, *exemples: Exemple) -> tuple[Document, dict[str, str | None]]:
    document = memoire.completer(lire(p), TYPE, exemples)
    return document, {c.cle: c.valeur for c in document.champs}


def test_la_place_corrigee_est_reprise() -> None:
    nouveau = releve("Yao Jean Exemple", "100003", "1 250,00")
    assert lire(nouveau).champs[0].valeur is None, "Les règles seules ne trouvent rien"
    document, valeurs = completer(nouveau, PREMIER)
    assert valeurs == {"contrat": "100003", "titulaire": "Yao Jean Exemple", "solde": "1250.00"}
    assert document.champs[0].modele == "memoire"
    assert f"contrat : {memoire.A_CONFIRMER}" in douter(document, TYPE)


def test_deux_corrections_semblables_suffisent() -> None:
    document, valeurs = completer(releve("Yao", "100003", "90,00"), PREMIER, SECOND)
    contrat = document.champs[0]
    assert (contrat.valeur, contrat.raison, contrat.score) == ("100003", None, 0.95)
    assert not [d for d in douter(document, TYPE) if d.startswith("contrat")]
    assert valeurs["solde"] == "90.00"


def test_un_bas_de_page_decale_est_suivi() -> None:
    long = releve("Yao", "100003", "90,00", "Virement reçu", "Frais bancaires")
    _, valeurs = completer(long, PREMIER)
    assert (valeurs["contrat"], valeurs["solde"]) == ("100003", "90.00")


@pytest.mark.parametrize(
    "autre",
    [
        page("RELEVÉ ANNUEL", "Solde 12,00"),
        page(
            "RELEVÉ ANNUEL établi par une autre banque",
            "Page unique sans détail",
            "Texte libre 777777 placé ici",
            "Votre autre référence habituelle     888888",
            "Solde 12,00",
        ),
    ],
)
def test_une_autre_presentation_n_est_pas_touchee(autre: Page) -> None:
    assert memoire.completer(lire(autre), TYPE, [PREMIER]).champs == lire(autre).champs


def test_une_valeur_impossible_n_est_pas_inventee() -> None:
    document, valeurs = completer(releve("Yao", "illisible", "90,00"), PREMIER, SECOND)
    assert valeurs["contrat"] is None
    assert document.champs[0].raison == lire(releve("Yao", "x", "1,00")).champs[0].raison


def test_corrections_contraires() -> None:
    faux = releve("Koffi", "100002", "80,00")
    mauvaise = Exemple([faux], {"solde": [m.id for m in faux.mots if m.texte == "10,00"]})
    document, _ = completer(releve("Yao", "100003", "90,00"), PREMIER, mauvaise)
    solde = {c.cle: c for c in document.champs}["solde"]
    assert solde.raison is None or "Plusieurs" in solde.raison


@pytest.mark.parametrize("ajoutees", [0, 1, 3])
def test_un_total_qui_change_de_page_est_suivi(ajoutees: int) -> None:
    def fichier(numero: str, total: str, pages: int) -> list[Page]:
        entete = page("BANQUE ESSAI Agence centrale", f"Votre conseiller      {numero}")
        suites = [
            page("Opérations du mois suivant", "Papier   12,00", numero=n + 2) for n in range(pages)
        ]
        bas = releve("Awa Essai", "", total).model_copy(update={"numero": pages + 2})
        mots = [m.model_copy(update={"id": m.id.replace("p1", f"p{pages + 2}")}) for m in bas.mots]
        return [entete, *suites, bas.model_copy(update={"mots": mots})]

    modele = fichier("100001", "500,00", 0)
    places = {"solde": [m.id for m in modele[1].mots if m.texte == "500,00"]}
    document = Document(document="x", pages=fichier("100002", "80,00", ajoutees))
    lu = analyse.analyser(document, [TYPE], "releve")
    solde = memoire.completer(lu, TYPE, [Exemple(modele, places)]).champs[2]
    assert (solde.valeur, solde.modele) == ("80.00", "memoire")
    assert solde.mots[0].startswith(f"p{ajoutees + 2}")
    assert solde.raison == memoire.A_CONFIRMER, "une seule correction compte une fois"


def test_un_tiret_seul_arrete_le_nom() -> None:
    _, valeurs = completer(releve("Yao Exemple - 2", "100003", "90,00"), PREMIER)
    assert valeurs["titulaire"] == "Yao Exemple"


def test_un_pied_de_page_reecrit_garde_la_presentation() -> None:
    """Tous les mots sont là, mais dix sur vingt-trois ont changé de place sur leur ligne."""
    bouges = "Agence centrale ANNUEL destiné client Document édité automatiquement sans signature"
    nouveau = releve("Yao", "100003", "90,00")
    decales = [
        m.model_copy(update={"position": (g + 0.1, h, d + 0.1, b)})
        if m.texte in bouges.split()
        else m
        for m in nouveau.mots
        for g, h, d, b in [m.position]
    ]
    _, valeurs = completer(nouveau.model_copy(update={"mots": decales}), PREMIER)
    assert valeurs["contrat"] == "100003"


@pytest.mark.parametrize("imprime", [": 100003", "100003 :", "– 100003", "- 100003"])
def test_un_signe_seul_ne_fait_pas_partie_d_un_numero(imprime: str) -> None:
    """« Contrat : 100003 » : le deux-points est un mot à part, collé à la zone."""
    document, valeurs = completer(releve("Yao", imprime, "90,00"), PREMIER, SECOND)
    contrat = document.champs[0]
    assert (valeurs["contrat"], contrat.texte_lu, len(contrat.mots)) == ("100003", "100003", 1)


def test_un_tiret_au_milieu_d_un_numero_est_garde() -> None:
    libre = TYPE.model_copy(deep=True)
    libre.champs[0].forme = None
    document = Document(document="x", pages=[releve("Yao", ": 1000 - 03", "90,00")])
    lu = memoire.completer(analyse.analyser(document, [libre]), libre, [PREMIER, SECOND])
    assert lu.champs[0].valeur == "1000 - 03"
