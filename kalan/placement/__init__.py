"""Tracé intelligent : retrouve la place d'une valeur d'après des documents où elle a été montrée.

Six techniques sont réunies : repères retrouvés malgré une lettre mal lue (Levenshtein), distances
apprises (Bayes), note de chaque place (Student), voisins sur la page (graphe), répartition entre
les champs (algorithme hongrois), puis une probabilité (empilement et calibration).
"""

import math
from collections.abc import Sequence
from dataclasses import dataclass

from kalan.extraction import memoire
from kalan.extraction.conversion import convertir
from kalan.extraction.memoire import A_CONFIRMER
from kalan.extraction.memoire import Exemple as Corrige
from kalan.extraction.regles import PLUSIEURS, isoler
from kalan.extraction.zone import permise
from kalan.modeles import Champ, Document, Page
from kalan.placement import pile
from kalan.placement.feuille import Feuille, Place
from kalan.placement.notes import Atelier, Exemple, repartir
from kalan.types import ChampAttendu, TypeAttendu

NOM = "placement"
SUR = 0.95
"""Probabilité à partir de laquelle une place n'a pas besoin d'être confirmée."""
INCERTAINE = "Place incertaine, à confirmer"
_EXEMPLES = 3
_PROCHE = 0.8
"""Un exemple bien moins ressemblant que le meilleur vient d'une autre présentation."""
_VIDE = 6.0
"""Coût d'un champ laissé vide : une place moins probable n'est pas proposée."""
_MINIMUM = 0.5
_LEVES = (None, A_CONFIRMER, PLUSIEURS)
"""Doutes sur la place, et non sur la lecture : une place sûre les lève."""


@dataclass(frozen=True)
class Choix:
    place: Place
    probabilite: float
    exemples: int
    """Documents où une personne a montré ce champ."""


def choisir(
    pages: Sequence[Page], exemples: Sequence[Corrige], attendu: TypeAttendu
) -> dict[str, Choix]:
    """La meilleure place de chaque champ montré dans au moins un exemple."""
    feuille = Feuille(pages)
    proches = _proches(feuille, exemples)
    if not proches:
        return {}
    notees = Atelier(feuille, proches, attendu).notees()
    modele = pile.livree()
    probables: dict[tuple[str, tuple[str, ...]], float] = {}
    possibles: dict[str, list[tuple[Place, float]]] = {}
    for cle, places in notees.items():
        brutes, justes = modele.noter([p.notes for p in places])
        possibles[cle] = [(p.place, -note) for p, note in zip(places, brutes, strict=True)]
        for p, juste in zip(places, justes, strict=True):
            probables[cle, p.place.mots] = juste
    return {
        cle: Choix(
            place, probables[cle, place.mots], sum(cle in exemple.places for exemple in proches)
        )
        for cle, place in repartir(possibles, _VIDE).items()
    }


def _proches(feuille: Feuille, exemples: Sequence[Corrige]) -> list[Exemple]:
    """Les exemples dont les textes imprimés ressemblent le plus à ceux du document."""
    lus = []
    for exemple in exemples:
        modele = Feuille(exemple.pages)
        montrees = {c: p for c, mots in exemple.places.items() if (p := modele.montree(mots))}
        if montrees and modele.reperes:
            communs = len(modele.reperes.keys() & feuille.reperes.keys())
            note = communs / math.sqrt(len(modele.reperes) * max(1, len(feuille.reperes)))
            lus.append((note, Exemple(modele, montrees)))
    lus.sort(key=lambda x: -x[0])
    return [e for note, e in lus[:_EXEMPLES] if note >= _PROCHE * lus[0][0]]


def completer(document: Document, attendu: TypeAttendu, exemples: Sequence[Corrige]) -> Document:
    """Confirme, complète ou met en doute ce que les libellés et les corrections ont donné."""
    demandes = [c for c in attendu.champs if any(c.cle in e.places for e in exemples)]
    if not demandes:
        return document
    trouves = choisir(document.pages, exemples, attendu)
    champs = [
        _reunir(champ, demande, trouve, document.pages)
        if (trouve := trouves.get(champ.cle)) and (demande := attendu.champ(champ.cle))
        else champ
        for champ in document.champs
    ]
    return document.model_copy(update={"champs": champs})


def _reunir(champ: Champ, demande: ChampAttendu, choix: Choix, pages: Sequence[Page]) -> Champ:
    if choix.probabilite < _MINIMUM:
        return champ
    page = pages[choix.place.page]
    mots = [m for m in page.mots if m.id in choix.place.mots]
    if not permise(pages, page, mots, demande):
        return champ
    texte = isoler(demande.genre, " ".join(m.texte for m in mots).lstrip(": "))
    valeur, raison = convertir(demande, texte, page.langue)
    if valeur is None:
        return champ
    sure = choix.probabilite >= SUR
    lecture = min((m.score for m in mots if m.score is not None), default=1.0)
    score = round(min(choix.probabilite, lecture), 4)
    if valeur == champ.valeur:
        # La mémoire et le tracé s'appuient alors sur le même document : ce n'est qu'un avis.
        seul = champ.modele == memoire.NOM and choix.exemples < 2
        if not sure or seul or champ.raison not in _LEVES:
            return champ
        return champ.model_copy(update={"raison": None, "score": max(score, champ.score or 0)})
    if champ.valeur is not None and champ.raison is None and champ.modele != memoire.NOM:
        # Deux méthodes sûres se contredisent : une personne choisit.
        return champ.model_copy(update={"raison": PLUSIEURS}) if sure else champ
    if champ.valeur is not None and not sure:
        # La mémoire recopie une place sans regarder ce qui est écrit : ce désaccord compte.
        return champ.model_copy(update={"raison": champ.raison or PLUSIEURS})
    if raison is None and not sure:
        raison = INCERTAINE
    elif raison is None and choix.exemples < 2:
        # Un seul document montré peut être une exception.
        raison = A_CONFIRMER
    return champ.model_copy(
        update={
            "texte_lu": texte,
            "valeur": valeur,
            "mots": [m.id for m in mots],
            "modele": NOM,
            "score": min(score, 0.5) if raison else score,
            "raison": raison,
        }
    )


__all__ = ["INCERTAINE", "NOM", "SUR", "Choix", "choisir", "completer"]
