"""Second lecteur : il confirme ou propose, et rien de ce qu'il invente n'est gardé."""

import json
import sys
from collections.abc import Mapping, Sequence
from pathlib import Path

import pytest
from test_analyse import champ, page
from test_libre import type_de

from kalan import chaine
from kalan.extraction import second
from kalan.extraction.nuextract import NuExtract
from kalan.extraction.second import DESACCORD, PROPOSE, Question
from kalan.llama import LectureIndisponible
from kalan.modeles import Champ, Document
from kalan.types import TypeAttendu
from kalan.valeurs import GenreChamp


class Faux:
    nom = "faux"

    def __init__(self, **reponses: str) -> None:
        self._reponses = reponses
        self.questions: dict[str, Question] = {}

    def lire(self, textes: Sequence[str], questions: Mapping[str, Question]) -> dict[str, str]:
        self.questions = dict(questions)
        return self._reponses


def lire(attendu: TypeAttendu, faux: Faux, *lignes: str) -> list[Champ]:
    lu = chaine.extraire(Document(document="x", pages=[page(*lignes)]), [attendu], attendu.code)
    return second.completer(lu, attendu, faux).champs


NUMERO = type_de(champ("numero", "numero", "Facture n°", obligatoire=True))


def test_seul_il_propose() -> None:
    (lu,) = lire(NUMERO, Faux(numero="FA-1"), "Votre pièce FA-1")
    assert (lu.valeur, lu.raison, lu.modele) == ("FA-1", PROPOSE, "faux")
    assert lu.mots == ["p1m3"]


def test_une_valeur_absente_du_document_est_ignoree() -> None:
    (lu,) = lire(NUMERO, Faux(numero="FA-99"), "Votre pièce FA-1")
    assert lu.valeur is None
    (lu,) = lire(NUMERO, Faux(numero="FA-1"), "Votre pièce FA-12")
    assert lu.valeur is None, "un morceau de mot n'est pas le mot"


def test_deux_lecteurs_d_accord_levent_le_doute() -> None:
    lignes = ("Facture n° FA-1", "Facture n° FA-2")
    (lu,) = lire(NUMERO, Faux(numero="FA-1"), *lignes)
    assert (lu.valeur, lu.raison) == ("FA-1", None)
    assert (lu.score or 0) >= 0.9


def test_deux_avis_contraires_vont_a_une_personne() -> None:
    (lu,) = lire(NUMERO, Faux(numero="CD-7"), "Facture n° FA-1", "Commande CD-7")
    assert (lu.valeur, lu.raison) == ("CD-7", DESACCORD)


def test_date_et_montant_compares_par_leur_valeur() -> None:
    attendu = type_de(champ("jour", "date"), champ("ttc", "montant"))
    jour, ttc = lire(
        attendu, Faux(jour="2026-12-24", ttc="1500.5"), "Le 24/12/2026", "Soit 1 500,50 €"
    )
    assert (jour.valeur, ttc.valeur) == ("2026-12-24", "1500.50")
    jour, _ = lire(attendu, Faux(jour="2026-12-25"), "Le 24/12/2026")
    assert jour.valeur is None


def test_le_calcul_confirme_ce_qu_il_propose() -> None:
    montants = [
        champ("ht", "montant", "Hors taxes"),
        champ("tva", "montant", "Taxe"),
        champ("ttc", "montant"),
    ]
    regle = {"regle": "calcul", "plus": ["ht", "tva"], "total": "ttc"}
    lignes = ("Hors taxes 100,00", "Taxe 18,00", "Somme 118,00", "Acompte 50,00")
    attendu = type_de(*montants, controles=[regle])
    assert lire(attendu, Faux(ttc="118"), *lignes)[2].raison is None
    assert lire(attendu, Faux(ttc="50"), *lignes)[2].raison == PROPOSE


def test_un_champ_sur_n_attend_pas_ce_lecteur() -> None:
    document = Document(document="x", pages=[page("Facture n° FA-1")])
    assert not second.a_relire(chaine.extraire(document, [NUMERO], "f"), NUMERO)
    vide = Document(document="x", pages=[page("Papier")])
    assert second.a_relire(chaine.extraire(vide, [NUMERO], "f"), NUMERO)


def test_manuscrit_et_iban_ne_sont_pas_demandes() -> None:
    attendu = type_de(
        champ("nom", "texte", manuscrit=True), champ("iban", "numero"), champ("ref", "numero")
    )
    faux = Faux()
    lire(attendu, faux, "Papier")
    assert list(faux.questions) == ["ref"]


def _nuextract(dossier: Path, reponse: str) -> NuExtract:
    (dossier / "llama-server").touch()
    (dossier / "modele.gguf").write_text(reponse, encoding="utf-8")
    lecteur = NuExtract(dossier / "llama-server", dossier / "modele.gguf")
    lecteur._commande[:1] = [sys.executable, str(Path(__file__).with_name("faux_llama.py"))]
    return lecteur


def test_nuextract_dans_un_processus_a_part(tmp_path: Path) -> None:
    questions = {
        "ttc": Question(GenreChamp.MONTANT),
        "mode": Question(GenreChamp.LISTE, ["Chèque", "Virement"]),
    }
    reponse = '{"ttc": 1234567890123.10, "mode": null, "autre": "x"}'
    with _nuextract(tmp_path, reponse) as lecteur:
        lu = lecteur.lire(["Total 10,00", "Pénalités de retard"], questions)
    assert lu == {"ttc": "1234567890123.10"}, "le montant ne passe pas par un flottant"
    recu = json.loads((tmp_path / "modele.gguf.recu").read_text(encoding="utf-8"))
    assert recu["texte"] == "Total 10,00"
    assert json.loads(recu["template"]) == {"ttc": "number", "mode": ["Chèque", "Virement"]}


def test_nuextract_repond_mal_ou_pas(tmp_path: Path) -> None:
    with _nuextract(tmp_path, "rien de bon") as lecteur:
        assert lecteur.lire(["x y z"], {"a": Question(GenreChamp.TEXTE)}) == {}
    with pytest.raises(LectureIndisponible, match="second lecteur"), _nuextract(tmp_path, "panne"):
        pass


def test_un_identifiant_n_est_pas_un_nom() -> None:
    client = type_de(champ("client", "texte"))
    (lu,) = lire(client, Faux(client="ab123-xy"), "Identifiant client : ab123-xy")
    assert lu.valeur is None


def test_le_nom_ecrit_seul_vaut_mieux_que_dans_une_adresse() -> None:
    fournisseur = type_de(champ("fournisseur", "texte"))
    (lu,) = lire(fournisseur, Faux(fournisseur="EXEMPLE"), "aide@exemple.fr", "EXEMPLE SAS")
    assert lu.valeur == "EXEMPLE"
