"""La chaîne complète : l'ordre des moteurs, et ce qui se passe quand l'un d'eux échoue."""

import logging
from collections.abc import Sequence

import pytest
from test_analyse import champ, page
from test_libre import Faux

from kalan import chaine
from kalan.controle import doutes
from kalan.evaluation import Reponse, evaluer
from kalan.extraction.libre import PROPOSE
from kalan.extraction.libre import Reponse as Place
from kalan.extraction.memoire import Exemple
from kalan.modeles import Document
from kalan.types import TypeAttendu

TYPE = TypeAttendu.model_validate(
    {
        "code": "f",
        "nom": "F",
        "titres": ["Facture"],
        "champs": [
            champ("numero", "numero", "Facture n°"),
            champ("ht", "montant"),
            champ("tva", "montant"),
            champ("ttc", "montant", obligatoire=True),
        ],
        "controles": [{"regle": "calcul", "plus": ["ht", "tva"], "total": "ttc", "taux": ["20"]}],
    }
)
FACTURE = page("FACTURE", "Pièce FA-1", "Net     100,00", "Taxe     20,00", "Somme     120,00")


def lire(aides: chaine.Aides | None = None) -> Document:
    return chaine.analyser(Document(document="x", pages=[FACTURE]), [TYPE], aides=aides)


def test_les_controles_voient_les_valeurs_finales() -> None:
    lu = lire()
    assert {c.cle: c.valeur for c in lu.champs}["ttc"] == "120.00"
    assert lu.controles == [], "le total trouvé par le calcul n'est plus signalé comme absent"


def test_extraire_ne_lance_aucun_controle() -> None:
    script = {"regle": "script", "nom": "Refus", "code": "const valider = () => ({ ok: false })"}
    type_ = TypeAttendu.model_validate(TYPE.model_dump(mode="json") | {"controles": [script]})
    document = Document(document="x", pages=[FACTURE])
    assert chaine.extraire(document, [type_]).controles == []
    messages = [c.message for c in chaine.analyser(document, [type_]).controles]
    assert messages == ["ttc : valeur obligatoire", "Le contrôle « Refus » a échoué"]


def test_le_modele_libre_ne_discute_pas_un_calcul() -> None:
    faux = Faux(numero=("FA-1", 0.9), ttc=("100,00", 0.99))
    champs = {c.cle: c for c in lire(chaine.Aides(libre=faux)).champs}
    assert (champs["numero"].valeur, champs["numero"].raison) == ("FA-1", PROPOSE)
    assert (champs["ttc"].valeur, champs["ttc"].raison) == ("120.00", None)


def test_un_modele_en_panne_ne_bloque_pas(caplog: pytest.LogCaptureFixture) -> None:
    class Panne:
        nom = "panne"

        def chercher(
            self, textes: Sequence[str], questions: Sequence[str]
        ) -> dict[str, list[Place]]:
            raise RuntimeError(textes[1])

    with caplog.at_level(logging.ERROR):
        assert lire(chaine.Aides(libre=Panne())) == lire()
    assert "RuntimeError" in caplog.text
    assert "FA-1" not in caplog.text, "un journal ne contient aucun texte du document"


def test_la_memoire_est_demandee_pour_le_type_reconnu() -> None:
    demandes = []

    def exemples(code: str) -> Sequence[Exemple]:
        demandes.append(code)
        return [Exemple([FACTURE], {"numero": ["p1m3"]})]

    autre = TypeAttendu(code="autre", nom="Autre", titres=["Relevé"])
    document = Document(document="x", pages=[FACTURE])
    chaine.extraire(document, [autre, TYPE], aides=chaine.Aides(exemples=exemples))
    assert demandes == ["f"]


def test_un_type_inconnu_reste_inconnu() -> None:
    lu = chaine.analyser(Document(document="x", pages=[page("Lettre")]), [TYPE])
    assert lu.type is not None
    assert (lu.type.valeur, lu.champs) == (None, [])
    assert doutes.chercher(lu, None)


def test_l_evaluation_mesure_la_chaine_entiere() -> None:
    vrai = {"numero": "FA-1", "ht": "100.00", "tva": "20.00", "ttc": "120.00"}
    exemple = (Document(document="x", pages=[FACTURE]), Reponse(type="f", champs=vrai))
    assert evaluer([exemple], [TYPE])[0].champs_exacts == 3
    avec = evaluer([exemple], [TYPE], libre=Faux(numero=("FA-1", 0.9)))[0]
    assert (avec.champs_exacts, avec.sans_intervention) == (4, 0)
