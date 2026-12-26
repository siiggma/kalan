"""Scripts de recherche : ils écartent ou baissent une réponse, et rien de plus."""

import pytest
from test_analyse import page
from test_zone import lire, regler

from kalan.extraction import script
from kalan.extraction.regles import PLUSIEURS, ExtracteurRegles
from kalan.types import TypeAttendu

ICI = page("Avoir 111111", "Facture 222222", "Note", "Dossier 333333")
CHERCHE = [{"sorte": "motif", "motif": r"\d{6}"}]


def test_noter_ecarte_une_mauvaise_reponse_sans_toucher_aux_autres_champs() -> None:
    code = """
    const noter = ({ reponse }) => {
      if (!reponse.ligne.includes('Facture')) return { score: 0, raison: 'Pas une facture' };
      return { score: reponse.score };
    };"""
    juge = regler("numero", recherches=CHERCHE, script=code)
    libre = regler("numero", "Dossier").model_copy(update={"cle": "autre"})
    attendu = TypeAttendu(code="t", nom="T", champs=[juge, libre])
    lus = ExtracteurRegles().extraire([ICI], attendu)
    assert [(c.valeur, c.raison) for c in lus] == [("222222", None), ("333333", None)]


def test_preparer_restreint_la_recherche() -> None:
    code = """
    const preparer = ({ reperes }) => {
      if (!reperes.note) return { ignorer: true };
      return { sous: reperes.note };
    };"""
    repere = {"texte": "Note", "nom": "note", "cote": "dessous"}
    lu = lire(regler("numero", recherches=CHERCHE, reperes=[repere], script=code), ICI)
    assert lu.valeur == "333333"
    par_nom = "const preparer = () => ({ au_dessus: 'note' });"
    seul = [{**repere, "presence": "facultatif", "cote": "dessus"}]
    lu = lire(regler("numero", recherches=CHERCHE, reperes=seul, script=par_nom), ICI)
    assert lu.raison == PLUSIEURS


def test_un_score_ne_peut_pas_monter() -> None:
    sans = lire(regler("numero", "Dossier"), ICI)
    plus = "const noter = () => ({ score: 1 });"
    assert lire(regler("numero", "Dossier", script=plus), ICI).score == sans.score
    moins = "const noter = () => ({ score: 0.4, raison: 'À revoir' });"
    lu = lire(regler("numero", "Dossier", script=moins), ICI)
    assert (lu.valeur, lu.score, lu.raison) == ("333333", 0.4, "À revoir")


@pytest.mark.parametrize(
    ("code", "message"),
    [
        ("const noter = () => { while (true) {} };", "temps permis"),
        ("const noter = (", "mal écrit"),
        ("const noter = () => ({ valeur: '999999', score: 1 });", "résultat valable"),
        ("const preparer = () => ({ inconnu: 1 });", "preparer"),
        ("const noter = () => { throw new Error('non') };", "erreur"),
    ],
)
def test_un_script_en_panne_demande_une_personne(code: str, message: str) -> None:
    lu = lire(regler("numero", "Dossier", script=code), ICI)
    assert lu.valeur == "333333"
    assert message in (lu.raison or "")
    assert lu.score == 0.5
    assert message in (script.essayer(code) or "")


def test_essayer_accepte_un_script_utile() -> None:
    assert script.essayer("const noter = ({ reponse }) => ({ score: reponse.score });") is None
    assert "ni « preparer »" in (script.essayer("const autre = 1;") or "")


def test_une_valeur_venue_d_ailleurs_passe_aussi_devant_le_script() -> None:
    from kalan import chaine
    from kalan.extraction.memoire import Exemple
    from kalan.modeles import Document

    refuse = "const noter = () => ({ score: 0 });"
    champ = regler("numero", script=refuse)
    mots = [m.id for m in ICI.mots if m.texte == "333333"]
    exemples = [Exemple([ICI], {champ.cle: mots})] * 2
    attendu = TypeAttendu(code="t", nom="T", champs=[champ])
    aides = chaine.Aides(exemples=lambda _: exemples)
    lu = chaine.extraire(Document(document="x", pages=[ICI]), [attendu], "t", aides).champs[0]
    assert (lu.valeur, lu.raison) == (None, script.ECARTEE)
