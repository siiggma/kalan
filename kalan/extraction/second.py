"""Un second lecteur, plus fort et plus lent, relit les champs que rien n'a prouvés.

Il peut écrire une valeur qui n'est pas dans le document. Sa réponse ne compte donc que si elle est
retrouvée dans les mots lus. Il ne décide jamais seul : deux lecteurs d'accord suffisent, un seul
propose, deux avis contraires vont à une personne.
"""

from collections.abc import Collection, Iterator, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from kalan.controle import doutes
from kalan.controle.regles import prouves as calcules
from kalan.extraction import calcul, cles, dates, memoire, mentions
from kalan.extraction.conversion import convertir
from kalan.extraction.libre import DESACCORD as LIBELLE_CONTESTE
from kalan.extraction.libre import PROPOSE as SANS_LIBELLE
from kalan.extraction.regles import PLUSIEURS, est_un_identifiant, isoler
from kalan.extraction.zone import permise
from kalan.modeles import Champ, Document, Mot, Page
from kalan.texte import Ligne, lignes, simplifier
from kalan.types import ChampAttendu, TypeAttendu
from kalan.valeurs import GenreChamp

PROPOSE = "Proposé par le second lecteur, à confirmer"
DESACCORD = "Les deux lecteurs donnent deux valeurs différentes"
ABSENT = "Le second lecteur n'a pas répondu"
_GENRES = {
    GenreChamp.TEXTE,
    GenreChamp.NUMERO,
    GenreChamp.DATE,
    GenreChamp.MONTANT,
    GenreChamp.LISTE,
}
_PREUVES = (calcul.NOM, cles.NOM, memoire.NOM, mentions.NOM)
_LEVES = (None, PLUSIEURS, SANS_LIBELLE, LIBELLE_CONTESTE)
"""Doutes sur l'endroit de la valeur. Un second avis les lève."""
_ACCORD, _DOUTE = 0.97, 0.5


@dataclass(frozen=True)
class Question:
    genre: GenreChamp
    options: Sequence[str] = ()


class SecondLecteur(Protocol):
    nom: str

    def lire(self, textes: Sequence[str], questions: Mapping[str, Question]) -> dict[str, str]:
        """Une valeur par question, sans celles qui restent sans réponse."""
        ...


@dataclass(frozen=True)
class _Lu:
    texte: str
    valeur: str
    raison: str | None
    mots: Sequence[Mot]


def a_relire(document: Document, attendu: TypeAttendu) -> bool:
    """Vrai si un champ douteux peut être aidé. Un document sûr n'attend pas ce lecteur."""
    demandes = _demandes(document, attendu)
    return any(d.champ in demandes for d in doutes.chercher(document, attendu))


def peut_aider(document: Document, attendu: TypeAttendu) -> bool:
    return bool(_demandes(document, attendu))


def completer(document: Document, attendu: TypeAttendu, lecteur: SecondLecteur) -> Document:
    demandes = _demandes(document, attendu)
    contenu = [(page, ligne) for page in document.pages for ligne in lignes(page)]
    if not demandes or not contenu:
        return document
    questions = _questions(demandes.values())
    reponses = lecteur.lire(
        [ligne.texte for _, ligne in contenu],
        {nom: Question(c.genre, c.options) for nom, c in questions.items()},
    )
    lus = {
        champ.cle: lu
        for nom, champ in questions.items()
        if nom in reponses and (lu := _retrouver(document.pages, contenu, champ, reponses[nom]))
    }
    champs = [_choisir(c, lus[c.cle], lecteur.nom) if c.cle in lus else c for c in document.champs]
    return document.model_copy(update={"champs": _par_le_calcul(champs, attendu, lecteur.nom)})


def _demandes(document: Document, attendu: TypeAttendu) -> dict[str, ChampAttendu]:
    """Un champ prouvé n'a rien à gagner. Un IBAN faux non plus : le même texte serait relu.

    Mais entre deux SIRET justes, ce lecteur peut dire lequel est celui du fournisseur.
    """
    surs = {c.cle: c.valeur for c in document.champs if c.valeur and c.raison is None}
    finis = {c.cle for c in document.champs if c.cle in surs and c.modele in _PREUVES}
    finis |= calcules(attendu, surs)
    entre_deux = {c.cle for c in document.champs if c.raison == PLUSIEURS}
    return {
        c.cle: c
        for c in attendu.champs
        if c.genre in _GENRES
        and not c.manuscrit
        and c.cle not in finis
        and (c.cle in entre_deux or not cles.a_une_cle(c))
    }


def _questions(champs: Collection[ChampAttendu]) -> dict[str, ChampAttendu]:
    """Le modèle comprend le nom du champ : « Date d'échéance » devient « date_d_echeance »."""
    noms = dict[str, ChampAttendu]()
    for champ in champs:
        nom = "_".join("".join(c if c.isalnum() else " " for c in simplifier(champ.nom)).split())
        noms[nom if nom and nom not in noms else f"{nom}_{champ.cle}"] = champ
    return noms


def _retrouver(
    pages: Sequence[Page], contenu: Sequence[tuple[Page, Ligne]], champ: ChampAttendu, dit: str
) -> _Lu | None:
    trouves: list[tuple[int, _Lu]] = []
    for page, ligne in contenu:
        for debut, fin in _places(ligne, champ.genre, dit):
            mots = ligne.mots(debut, fin)
            if not mots or any(m.manuscrit for m in mots):
                continue
            if est_un_identifiant(champ, ligne.texte[:debut]):
                continue
            texte = ligne.texte[debut:fin]
            valeur, raison = convertir(champ, isoler(champ.genre, texte), page.langue)
            if valeur is None or not permise(pages, page, mots, champ):
                continue
            if champ.genre in (GenreChamp.DATE, GenreChamp.MONTANT) and not _egal(
                champ, valeur, dit
            ):
                continue
            trouves.append((_nettete(ligne, debut, fin, dit), _Lu(texte, valeur, raison, mots)))
    # À égalité, `max` garde la première place de la page.
    return max(trouves, key=lambda t: t[0])[1] if trouves else None


def _nettete(ligne: Ligne, debut: int, fin: int, dit: str) -> int:
    """« EXEMPLE » écrit seul vaut mieux que « exemple » pris dans « aide@exemple.fr »."""
    colles = ligne.texte[max(debut - 1, 0) : debut] + ligne.texte[fin : fin + 2].rstrip(" .,;:)")
    seul = not colles.strip(" \t(")
    return 2 * seul + (ligne.texte[debut:fin] == dit)


def _egal(champ: ChampAttendu, valeur: str, dit: str) -> bool:
    """La date et le montant sont comparés par leur valeur : « 09/06/24 » est 2024-06-09."""
    if champ.genre is GenreChamp.DATE:
        return valeur == dit[:10]
    return calcul.nombre(valeur) == calcul.nombre(dit)


def _places(ligne: Ligne, genre: GenreChamp, dit: str) -> Iterator[tuple[int, int]]:
    if genre is GenreChamp.DATE:
        debut = 0
        while trouve := dates.reperer(ligne.simple, debut, len(ligne.simple)):
            yield trouve
            debut = trouve[1]
    elif genre is GenreChamp.MONTANT:
        yield from calcul.places(ligne)
    else:
        yield from _texte(ligne, dit)


def _texte(ligne: Ligne, dit: str) -> Iterator[tuple[int, int]]:
    """Le même texte, sans regarder les espaces ni la ponctuation, sur des mots entiers."""
    voulu = "".join(c for c in simplifier(dit) if c.isalnum())
    rangs = [i for i, c in enumerate(ligne.simple) if c.isalnum()]
    serre = "".join(ligne.simple[i] for i in rangs)
    ou = serre.find(voulu) if voulu else -1
    while ou >= 0:
        debut, fin = rangs[ou], rangs[ou + len(voulu) - 1] + 1
        libre_avant = debut == 0 or not ligne.simple[debut - 1].isalnum()
        libre_apres = fin == len(ligne.simple) or not ligne.simple[fin].isalnum()
        if libre_avant and libre_apres and "\t" not in ligne.texte[debut:fin]:
            yield debut, fin
        ou = serre.find(voulu, ou + 1)


def _choisir(champ: Champ, lu: _Lu, nom: str) -> Champ:
    if champ.valeur == lu.valeur:
        # Une date ambiguë reste un doute : relire le même texte ne le lève pas.
        if champ.raison not in _LEVES:
            return champ
        scores = [m.score for m in lu.mots if m.score is not None]
        accord = min([_ACCORD, *scores])
        return champ.model_copy(update={"raison": None, "score": max(champ.score or 0, accord)})
    return champ.model_copy(
        update={
            "texte_lu": lu.texte,
            "valeur": lu.valeur,
            "mots": [m.id for m in lu.mots],
            "modele": nom,
            "score": _DOUTE,
            "raison": lu.raison or (DESACCORD if champ.valeur else PROPOSE),
        }
    )


def _par_le_calcul(champs: Sequence[Champ], attendu: TypeAttendu, nom: str) -> list[Champ]:
    """HT + TVA = TTC confirme un montant que ce lecteur est seul à proposer."""
    valeurs = {c.cle: c.valeur for c in champs if c.valeur}
    justes = calcules(attendu, valeurs, [c.cle for c in champs if c.raison])
    return [
        c.model_copy(update={"raison": None, "score": _ACCORD})
        if c.cle in justes and c.modele == nom and c.raison in (PROPOSE, DESACCORD)
        else c
        for c in champs
    ]
