"""Combine les règles avec un modèle qui comprend le nom d'un champ, comme GLiNER.

Ce modèle se trompe parfois en étant sûr de lui. Il ne décide donc jamais seul : il confirme ce que
les règles ont trouvé, signale un désaccord, ou propose une valeur à confirmer.
"""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from kalan.extraction import cles
from kalan.extraction.conversion import convertir
from kalan.extraction.regles import PLUSIEURS, est_un_identifiant, isoler
from kalan.extraction.zone import permise
from kalan.modeles import Champ, Document, Mot
from kalan.texte import Ligne, lignes, simplifier
from kalan.types import ChampAttendu, TypeAttendu
from kalan.valeurs import GenreChamp

PROPOSE = "Trouvé sans libellé, à confirmer"
DESACCORD = "Le libellé et le modèle donnent deux valeurs différentes"
_GENRES = {GenreChamp.TEXTE, GenreChamp.NUMERO, GenreChamp.DATE, GenreChamp.MONTANT}
_ACCORD, _DOUTE = 0.97, 0.5
_PROPRES = {GenreChamp.TEXTE, GenreChamp.DATE}
"""Genres où deux champs avec la même valeur montrent une erreur : client et fournisseur, date et
échéance. Un montant peut se répéter, comme un total sans TVA."""
_FORT = 0.9
"""Score à partir duquel le modèle peut mettre en doute un libellé."""


class ModeleLibreIllisible(Exception):
    """Un fichier du modèle est absent ou abîmé."""


@dataclass(frozen=True)
class Reponse:
    ligne: int
    debut: int
    fin: int
    score: float


class LecteurLibre(Protocol):
    nom: str

    def chercher(self, textes: Sequence[str], questions: Sequence[str]) -> dict[str, list[Reponse]]:
        """Pour chaque question, des places dans ces lignes, de la plus sûre à la moins sûre."""
        ...


@dataclass(frozen=True)
class _Lu:
    texte: str
    valeur: str
    raison: str | None
    mots: Sequence[Mot]
    score: float


def completer(
    document: Document,
    attendu: TypeAttendu,
    lecteur: LecteurLibre,
    prouves: Collection[str] = (),
) -> Document:
    """`prouves` : champs déjà confirmés autrement, par un calcul ou par des corrections."""
    demandes = {c.cle: c for c in attendu.champs if c.genre in _GENRES and not c.manuscrit}
    utiles = [c for c in document.champs if c.cle in demandes and c.cle not in prouves]
    contenu = [(page, ligne) for page in document.pages for ligne in lignes(page)]
    if not utiles or not contenu:
        return document
    # Toutes les questions sont posées ensemble : « date » se distingue mieux à côté d'« échéance ».
    questions = {cle: c.nom.lower() for cle, c in demandes.items()}
    textes = [ligne.texte for _, ligne in contenu]
    reponses = lecteur.chercher(textes, list(dict.fromkeys(questions.values())))
    possibles: dict[str, list[_Lu]] = {c.cle: [] for c in utiles}
    for cle, trouves in possibles.items():
        for reponse in reponses[questions[cle]]:
            page, ligne = contenu[reponse.ligne]
            lu = _lire(demandes[cle], ligne, reponse, page.langue)
            if lu and permise(document.pages, page, lu.mots, demandes[cle]):
                trouves.append(lu)
    lus = {c.cle: possibles[c.cle][0] for c in utiles if c.valeur and possibles[c.cle]}
    lus |= _proposer(document, demandes, {c.cle: possibles[c.cle] for c in utiles if not c.valeur})
    champs = [
        # Sur un nom, il confond souvent le client et le fournisseur : le libellé l'emporte.
        _choisir(c, lus[c.cle], lecteur.nom, demandes[c.cle].genre is not GenreChamp.TEXTE)
        if c.cle in lus
        else c
        for c in document.champs
    ]
    return document.model_copy(update={"champs": champs})


def _proposer(
    document: Document, demandes: Mapping[str, ChampAttendu], possibles: Mapping[str, list[_Lu]]
) -> dict[str, _Lu]:
    """Valeurs des champs vides. La réponse la plus sûre se sert en premier."""

    def marque(cle: str, valeur: str) -> tuple[GenreChamp, str]:
        return demandes[cle].genre, simplifier(valeur)

    prises = {marque(c.cle, c.valeur) for c in document.champs if c.valeur and c.cle in demandes}
    ordre = sorted(
        ((lu.score, cle, lu) for cle, trouves in possibles.items() for lu in trouves),
        key=lambda x: -x[0],
    )
    choisis: dict[str, _Lu] = {}
    for _, cle, lu in ordre:
        double = demandes[cle].genre in _PROPRES and marque(cle, lu.valeur) in prises
        if cle in choisis or double or not cles.acceptable(demandes[cle], lu.valeur):
            continue
        choisis[cle] = lu
        prises.add(marque(cle, lu.valeur))
    return choisis


def _lire(champ: ChampAttendu, ligne: Ligne, reponse: Reponse, langue: str | None) -> _Lu | None:
    texte = ligne.texte[reponse.debut : reponse.fin]
    mots = ligne.mots(reponse.debut, reponse.fin)
    if "\t" in texte or not mots or any(m.manuscrit for m in mots):
        return None
    if est_un_identifiant(champ, ligne.texte[: reponse.debut]):
        return None
    valeur, raison = convertir(champ, isoler(champ.genre, texte), langue)
    if valeur is None:
        return None
    if champ.genre is GenreChamp.NUMERO and not any(c.isdigit() for c in valeur):
        return None
    lecture = min([reponse.score, *(m.score for m in mots if m.score is not None)])
    return _Lu(texte, valeur, raison, mots, lecture)


def _choisir(champ: Champ, lu: _Lu, nom: str, conteste: bool) -> Champ:
    """`conteste` : le modèle est assez bon sur ce genre pour mettre un libellé en doute."""
    if champ.valeur is None:
        return champ.model_copy(
            update={
                "texte_lu": lu.texte,
                "valeur": lu.valeur,
                "mots": [m.id for m in lu.mots],
                "modele": nom,
                "score": round(min(lu.score, _DOUTE), 4),
                "raison": lu.raison or PROPOSE,
            }
        )
    if champ.valeur == lu.valeur:
        # Une date ambiguë ou une forme refusée reste un doute : le modèle ne sait pas le lever.
        if champ.raison not in (None, PLUSIEURS):
            return champ
        accord = min([_ACCORD, *(m.score for m in lu.mots if m.score is not None)])
        return champ.model_copy(update={"raison": None, "score": max(champ.score or 0, accord)})
    if champ.raison is None and lu.score >= _FORT and conteste:
        return champ.model_copy(
            update={"raison": DESACCORD, "score": min(champ.score or 0, _DOUTE)}
        )
    return champ
