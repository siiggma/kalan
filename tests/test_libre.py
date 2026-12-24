"""Combinaison des règles et d'un modèle libre. Le modèle est remplacé par un faux."""

from collections.abc import Sequence

import pytest
from test_analyse import champ, page

from kalan import analyse
from kalan.controle.regles import prouves
from kalan.extraction import libre
from kalan.extraction.libre import DESACCORD, PROPOSE, Reponse
from kalan.extraction.regles import PLUSIEURS
from kalan.modeles import Champ, Document
from kalan.types import TypeAttendu


class Faux:
    nom = "faux"

    def __init__(self, **reponses: tuple[str, float]) -> None:
        self._reponses = reponses
        self.appels = 0

    def chercher(self, textes: Sequence[str], questions: Sequence[str]) -> dict[str, list[Reponse]]:
        self.appels += 1
        return {q: self._places(textes, *self._reponses.get(q, ("", 0))) for q in questions}

    def _places(self, textes: Sequence[str], voulu: str, score: float) -> list[Reponse]:
        rang = next((i for i, t in enumerate(textes) if voulu and voulu in t), None)
        if rang is None:
            return []
        debut = textes[rang].index(voulu)
        return [Reponse(rang, debut, debut + len(voulu), score)]


def lire(attendu: TypeAttendu, faux: Faux, *lignes: str, sauf: Sequence[str] = ()) -> list[Champ]:
    document = Document(document="x", pages=[page(*lignes)])
    lu = analyse.analyser(document, [attendu], attendu.code)
    return libre.completer(lu, attendu, faux, sauf).champs


def type_de(*champs: dict[str, object], **autres: object) -> TypeAttendu:
    return TypeAttendu.model_validate({"code": "f", "nom": "F", "champs": list(champs), **autres})


NUMERO = type_de(champ("numero", "numero", "Facture n°"))


def test_accord_leve_le_doute_entre_plusieurs_valeurs() -> None:
    lignes = ("Facture n° FA-1", "Facture n° FA-2")
    (lu,) = lire(NUMERO, Faux(), *lignes)
    assert lu.raison == PLUSIEURS
    (lu,) = lire(NUMERO, Faux(numero=("FA-1", 0.6)), *lignes)
    assert (lu.valeur, lu.raison) == ("FA-1", None)
    assert (lu.score or 0) >= 0.9


def test_desaccord_demande_une_personne() -> None:
    lignes = ("Facture n° FA-1", "Commande CD-7")
    (lu,) = lire(NUMERO, Faux(numero=("CD-7", 0.95)), *lignes)
    assert (lu.valeur, lu.raison) == ("FA-1", DESACCORD)
    (lu,) = lire(NUMERO, Faux(numero=("CD-7", 0.6)), *lignes)
    assert lu.raison is None, "un modèle peu sûr ne discute pas un libellé"


def test_un_nom_lu_par_son_libelle_n_est_pas_conteste() -> None:
    attendu = type_de(champ("client", "texte", "Client"))
    (lu,) = lire(attendu, Faux(client=("Garage Fictif", 0.99)), "Garage Fictif", "Client : Awa")
    assert (lu.valeur, lu.raison) == ("Awa", None)


def test_seul_il_propose_mais_ne_decide_pas() -> None:
    (lu,) = lire(NUMERO, Faux(numero=("FA-1", 0.99)), "Votre pièce FA-1")
    assert (lu.valeur, lu.raison, lu.modele) == ("FA-1", PROPOSE, "faux")
    assert (lu.score or 0) <= 0.5
    assert lu.mots == ["p1m3"]


def test_une_reponse_du_mauvais_genre_est_ignoree() -> None:
    (lu,) = lire(NUMERO, Faux(numero=("pièce", 0.99)), "Votre pièce FA-1")
    assert lu.valeur is None


def test_manuscrit_et_champs_prouves_ne_sont_pas_demandes() -> None:
    attendu = type_de(champ("numero", "numero", "Facture n°", manuscrit=True))
    faux = Faux(numero=("FA-1", 0.99))
    (lu,) = lire(attendu, faux, "Votre pièce FA-1")
    assert lu.valeur is None
    (lu,) = lire(NUMERO, faux, "Facture n° FA-2", "pièce FA-1", sauf=["numero"])
    assert (lu.valeur, lu.raison, faux.appels) == ("FA-2", None, 0)


@pytest.mark.parametrize(
    ("proposes", "surs"),
    [
        ([], {"ht", "tva", "ttc"}),
        (["ttc"], {"ht", "tva", "ttc"}),
        (["tva"], {"ht", "tva", "ttc"}),
        (["ht", "tva"], {"ttc"}),
    ],
)
def test_une_somme_ne_dit_pas_lequel_est_la_taxe(proposes: list[str], surs: set[str]) -> None:
    montants = [champ(c, "montant") for c in ("ht", "tva", "ttc")]
    regle = {"regle": "calcul", "plus": ["ht", "tva"], "total": "ttc"}
    attendu = type_de(*montants, controles=[regle])
    valeurs = {"ht": "18", "tva": "100", "ttc": "118"}
    assert prouves(attendu, valeurs, proposes) == surs
