"""Repères réglés à la main, recherches dans l'ordre et zone qui suit un repère."""

import pytest
from pydantic import ValidationError
from test_analyse import page
from test_zone import autour, lire, regler

from kalan.extraction.memoire import Exemple
from kalan.extraction.regles import LOIN_DU_REPERE, PLUSIEURS, SANS_REPONSE, repondre
from kalan.extraction.reperes import ANCRE_ABSENTE, REPERE_ABSENT, SANS_REPERE, ecart, noter
from kalan.extraction.voisins import proposer_ancres, proposer_reperes, regler_repere
from kalan.modeles import Page
from kalan.types import ChampAttendu

FACTURE = page(
    "FACTURE FR-2026-0042",
    "Fournisseur",
    "Dossier 100001",
    "Client",
    "Dossier 100002",
    "Reste 250,00 FCFA",
    "Solde 1 250,00 FCFA",
    "Tel 07 00 00 00 01",
    "24/12/2026",
    "25/01/2027",
)


def reperes(*autour_de: tuple[str, str], **plus: object) -> list[dict[str, object]]:
    return [{"texte": t, "cote": c, **plus} for t, c in autour_de]


def test_un_champ_mal_trouve_est_corrige_par_un_repere() -> None:
    assert lire(regler("numero", "Dossier"), FACTURE).raison == PLUSIEURS
    sous = regler("numero", "Dossier", reperes=reperes(("Client", "dessous")))
    lu = lire(sous, FACTURE)
    assert (lu.valeur, lu.raison) == ("100002", None)


def test_entre_deux_reperes() -> None:
    entre = reperes(("Fournisseur", "dessous"), ("Client", "dessus"))
    lu = lire(regler("numero", "Dossier", reperes=entre), FACTURE)
    assert (lu.valeur, lu.raison) == ("100001", None)


def test_un_repere_absent_ne_bloque_pas_sauf_s_il_est_obligatoire() -> None:
    libre = regler("montant", "Solde", reperes=reperes(("Avoir", "dessous")))
    assert lire(libre, FACTURE).valeur == "1250.00"
    exige = regler(
        "montant", "Solde", reperes=reperes(("Avoir", "dessous"), presence="obligatoire")
    )
    assert lire(exige, FACTURE).valeur is None


def test_un_repere_interdit_ecarte_la_page() -> None:
    condition = page("CONDITIONS", "Solde 9,00").model_copy(update={"numero": 2})
    seul = regler("montant", "Solde")
    assert lire(seul, FACTURE, condition).raison == PLUSIEURS
    sans = regler(
        "montant", "Solde", reperes=reperes(("Conditions", "dessous"), presence="interdit")
    )
    lu = lire(sans, FACTURE, condition)
    assert (lu.valeur, lu.raison) == ("1250.00", None)


def test_note_floue_selon_la_distance() -> None:
    mots = [m for m in FACTURE.mots if m.texte == "24/12/2026"]
    base = {"texte": "Client", "cote": "dessous", "tolerance": 5}
    juste = distance_de(FACTURE, "Client", mots[0].id)

    def note(decalage: float) -> float:
        champ = regler("date", reperes=[{**base, "distance": juste + decalage}])
        return noter(FACTURE, mots, champ)

    assert note(0) == note(4.9) == 1
    assert note(7.5) == pytest.approx(0.5, abs=0.01)
    assert note(10.1) == 0


def distance_de(ici: Page, texte: str, mot: str) -> float:
    repere = [m for m in ici.mots if m.texte == texte]
    trouvee = ecart(ici, repere, [m for m in ici.mots if m.id == mot], "dessous")
    assert trouvee is not None
    return trouvee


def test_une_valeur_un_peu_loin_reste_a_confirmer() -> None:
    mot = next(m.id for m in FACTURE.mots if m.texte == "24/12/2026")
    loin = distance_de(FACTURE, "Client", mot) + 7.5
    voulu = regler(
        "date",
        recherches=[{"sorte": "date", "au": "2026-12-31"}],
        reperes=reperes(("Client", "dessous"), distance=loin),
    )
    lu = lire(voulu, FACTURE)
    assert (lu.valeur, lu.raison) == ("2026-12-24", LOIN_DU_REPERE)
    assert lu.score is not None and lu.score < 0.6


def test_aucune_valeur_a_la_bonne_place() -> None:
    voulu = regler("montant", "Reste", reperes=reperes(("Solde", "dessous")))
    lu = lire(voulu, FACTURE)
    assert (lu.valeur, lu.raison) == (None, SANS_REPERE)


@pytest.mark.parametrize(
    ("genre", "recherche", "valeur"),
    [
        ("numero", {"sorte": "motif", "motif": r"FR-\d{4}-\d{4}"}, "FR-2026-0042"),
        ("numero", {"sorte": "motif", "motif": r"fr-\d{4}-\d{4}", "casse": True}, None),
        ("numero", {"sorte": "motif", "motif": r"FR-\d{4}"}, None),
        ("montant", {"sorte": "motif", "motif": r"1 250,00 FCFA"}, "1250.00"),
        (
            "numero",
            {"sorte": "signes", "majuscules": True, "autres": "-", "mini": 12},
            "FR-2026-0042",
        ),
        ("date", {"sorte": "date", "du": "2027-01-01"}, "2027-01-25"),
        ("montant", {"sorte": "montant", "devise": "FCFA", "mini": "1000"}, "1250.00"),
        ("montant", {"sorte": "montant", "devise": "€"}, None),
        ("texte", {"sorte": "telephone", "chiffres": 10}, "07 00 00 00 01"),
        ("texte", {"sorte": "telephone", "chiffres": 9}, None),
        ("numero", {"sorte": "libelle", "libelles": ["Facture"]}, "FR-2026-0042"),
    ],
)
def test_chaque_recherche(genre: str, recherche: dict[str, object], valeur: str | None) -> None:
    lu = lire(regler(genre, recherches=[recherche]), FACTURE)
    assert lu.valeur == valeur
    assert lu.raison == (None if valeur else SANS_REPONSE)


def test_ordre_jour_mois_choisi_par_la_personne() -> None:
    ambigu = page("Émis 03/04/2026").model_copy(update={"langue": "en"})
    for ordre, valeur in (("jour_mois", "2026-04-03"), ("mois_jour", "2026-03-04")):
        lu = lire(regler("date", recherches=[{"sorte": "date", "ordre": ordre}]), ambigu)
        assert (lu.valeur, lu.raison) == (valeur, None)


def test_les_recherches_passent_dans_l_ordre() -> None:
    motif = {"sorte": "motif", "motif": r"FR-\d{4}-\d{4}"}
    rien = {"sorte": "motif", "motif": r"ZZ\d+"}
    voulu = regler("numero", "Absent", recherches=[rien, motif])
    assert lire(voulu, FACTURE).valeur == "FR-2026-0042"
    # Le libellé donne deux réponses : la recherche suivante décide.
    assert lire(regler("numero", "Dossier", recherches=[motif]), FACTURE).valeur == "FR-2026-0042"
    # Un libellé sûr passe avant les recherches.
    assert lire(regler("numero", "Facture", recherches=[rien]), FACTURE).valeur == "FR-2026-0042"


@pytest.mark.parametrize(
    ("choix", "valeur"),
    [("premiere", "250.00"), ("derniere", "1250.00"), ("plus_grande", "1250.00")],
)
def test_choix_parmi_plusieurs_reponses(choix: str, valeur: str) -> None:
    recherches = [{"sorte": "montant", "devise": "FCFA"}]
    assert lire(regler("montant", recherches=recherches), FACTURE).raison == PLUSIEURS
    lu = lire(regler("montant", recherches=recherches, choix=choix), FACTURE)
    assert (lu.valeur, lu.raison) == (valeur, None)


def test_la_plus_proche_du_repere() -> None:
    voulu = regler(
        "date",
        recherches=[{"sorte": "date"}],
        choix="proche",
        reperes=reperes(("Client", "dessous")),
    )
    assert lire(voulu, FACTURE).valeur == "2026-12-24"


def test_toutes_les_reponses_pour_l_ecran() -> None:
    voulu = regler("numero", "Facture", recherches=[{"sorte": "motif", "motif": r"\d{6}"}])
    reponses = repondre([FACTURE], voulu)
    assert [(r.recherche, r.valeur, r.retenue) for r in reponses] == [
        (0, "FR-2026-0042", True),
        (1, "100001", False),
        (1, "100002", False),
    ]


def test_libelle_tres_mal_lu() -> None:
    mal_lu = page("S0ldc 40,00")
    assert lire(regler("montant", "Solde"), mal_lu).valeur is None
    assert lire(regler("montant", "Solde", exactitude="large"), mal_lu).valeur is None
    mal_lu = page("So1de 40,00")
    assert lire(regler("montant", "Solde", exactitude="large"), mal_lu).valeur == "40.00"
    assert lire(regler("montant", "Soldes", exactitude="exacte"), FACTURE).valeur is None


def ancree(valeur: str, repere: str) -> ChampAttendu:
    return regler(
        "numero",
        zone=autour(valeur, FACTURE),
        ancre={"texte": repere, "position": autour(repere, FACTURE)},
    )


def test_la_zone_suit_son_repere() -> None:
    glissee = page("FACTURE", "Papier", "Encre", "Fournisseur", "Dossier 100007", "Client")
    voulu = ancree("100001", "Fournisseur")
    assert lire(voulu, FACTURE).valeur == "100001"
    lu = lire(voulu, glissee)
    assert (lu.valeur, lu.raison) == ("100007", None)


def test_repere_de_la_zone_absent() -> None:
    sans = page("FACTURE", "Vendeur", "Dossier 100007")
    lu = lire(ancree("100001", "Fournisseur"), sans)
    assert (lu.valeur, lu.raison) == ("100007", ANCRE_ABSENTE)


def test_reperes_proposes_autour_d_une_valeur() -> None:
    def exemple(ici: Page, texte: str) -> Exemple:
        return Exemple([ici], {"dossier": [m.id for m in ici.mots if m.texte == texte]})

    voisins = proposer_reperes("dossier", [exemple(FACTURE, "100002")])
    trouves = {v.repere.cote: v.repere for v in voisins}
    assert trouves["dessous"].texte == "Client"
    autre = page("Client", "Papier", "Dossier 100009", "Reste 1,00")
    plusieurs = proposer_reperes("dossier", [exemple(FACTURE, "100002"), exemple(autre, "100009")])
    dessous = next(v for v in plusieurs if v.repere.cote == "dessous")
    assert (dessous.repere.texte, dessous.exemples) == ("Client", 2)
    seul = trouves["dessous"]
    assert seul.distance is not None and dessous.repere.distance is not None
    assert dessous.repere.distance > seul.distance
    reglages = [v.repere.model_dump() for v in plusieurs]
    for ici, valeur in ((FACTURE, "100002"), (autre, "100009")):
        assert lire(regler("numero", "Dossier", reperes=reglages), ici).valeur == valeur


@pytest.mark.parametrize(
    "faux",
    [
        {"recherches": [{"sorte": "motif", "motif": "("}]},
        {"recherches": [{"sorte": "motif", "motif": ""}]},
        {"recherches": [{"sorte": "signes", "mini": 9, "maxi": 3}]},
        {"recherches": [{"sorte": "signes", "chiffres": False}]},
        {"recherches": [{"sorte": "telephone", "indicatif": "225"}]},
        {"recherches": [{"sorte": "inconnue"}]},
        {"reperes": [{"texte": "A"}] * 11},
    ],
)
def test_reglages_refuses(faux: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        regler("numero", **faux)


def test_un_motif_trop_lent_ne_bloque_pas() -> None:
    lente = page("a" * 60 + "!")
    voulu = regler("numero", recherches=[{"sorte": "motif", "motif": r"(a+)+b"}])
    assert lire(voulu, lente).valeur is None


def test_un_cadre_trop_court_ne_coupe_pas_un_montant() -> None:
    court = autour("250,00", page("Solde   250,00"))
    lu = lire(regler("montant", zone=court), page("Solde 1 250,00"))
    assert (lu.valeur, lu.raison) == ("1250.00", None)


def test_sans_libelle_ni_repere_une_personne_confirme() -> None:
    voulu = regler(
        "date",
        recherches=[{"sorte": "date", "au": "2026-12-31"}],
        reperes=reperes(("Avoir", "dessous")),
    )
    lu = lire(voulu, FACTURE)
    assert (lu.valeur, lu.raison) == ("2026-12-24", REPERE_ABSENT)


def test_un_repere_montre_est_mesure() -> None:
    def ids(*textes: str) -> list[str]:
        return [m.id for m in FACTURE.mots if m.texte in textes]

    dessous = regler_repere(FACTURE, ids("Client"), ids("100002"))
    assert dessous is not None and dessous.distance is not None
    assert (dessous.texte, dessous.cote) == ("Client", "dessous")
    droite = regler_repere(FACTURE, ids("Reste"), ids("250,00")[:1])
    assert droite is not None
    assert (droite.texte, droite.cote, droite.distance) == ("Reste", "droite", None)
    seul = regler_repere(FACTURE, ids("Client"), [])
    assert seul is not None and seul.distance is None
    assert regler_repere(FACTURE, [], ids("100002")) is None


def test_ancres_proposees_pour_une_zone() -> None:
    zone = autour("100001", FACTURE)
    textes = [a.texte for a in proposer_ancres(FACTURE, zone, [])]
    assert "Fournisseur" in textes and "Client" in textes
    autre = page("Client", "Papier")
    assert [a.texte for a in proposer_ancres(FACTURE, zone, [[autre]])] == ["Client"]


def test_une_valeur_voisine_n_est_pas_un_repere() -> None:
    collee = page("Total HT : 100,00", "TVA 18 % : 18,00", "Total TTC : 118,00")
    choisi = [m.id for m in collee.mots if m.texte == "100,00"]
    (droite, *_) = proposer_reperes("ht", [Exemple([collee], {"ht": choisi})])
    assert (droite.repere.texte, droite.repere.cote, droite.conseille) == (
        "Total HT",
        "droite",
        True,
    )
    textes = [a.texte for a in proposer_ancres(collee, autour("100,00", collee), [])]
    assert textes == ["Total HT", "Total TTC", "TVA"]
