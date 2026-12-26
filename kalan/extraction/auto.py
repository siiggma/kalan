"""Tracé automatique : règle seul les recherches des champs montrés sur des exemples.

Plusieurs réglages sont construits pour chaque champ, puis essayés. Chaque exemple est lu avec un
réglage appris sur les autres : le réglage gardé est celui qui a vraiment retrouvé les valeurs.
"""

import re
from collections.abc import Iterator, Mapping, Sequence
from dataclasses import dataclass
from itertools import groupby

from kalan.extraction.memoire import Exemple
from kalan.extraction.proposition import Proposition, deviner, proposer
from kalan.extraction.regles import ExtracteurRegles
from kalan.extraction.reperes import boite
from kalan.extraction.voisins import proposer_ancres, proposer_reperes
from kalan.modeles import Mot, Page, Position
from kalan.placement.feuille import Feuille
from kalan.texte import simplifier
from kalan.types import ChampAttendu, TypeAttendu
from kalan.valeurs import GenreChamp

_EXEMPLES_MAX = 10
_LIBELLES_MAX = 5
_MARGE_X, _MARGE_Y = 0.01, 0.004
_CHAMPS_MAX = 40
_REGLES = (
    "libelles",
    "cote",
    "zone",
    "ancre",
    "secours",
    "reperes",
    "recherches",
    "choix",
    "forme",
)


@dataclass(frozen=True)
class Reglage:
    champ: ChampAttendu
    methode: str
    """Nom du réglage retenu, à montrer à la personne. Vide : aucun ne retrouve la valeur."""
    justes: int
    essais: int
    """Exemples lus sans avoir servi au réglage. 0 : un seul exemple, rien n'est mesuré."""


@dataclass(frozen=True)
class Detecte:
    """Une valeur imprimée près d'un libellé, que la personne peut garder comme champ."""

    nom: str
    page: int
    proposition: Proposition


def regler(champs: Sequence[ChampAttendu], exemples: Sequence[Exemple]) -> list[Reglage]:
    """Un réglage par champ montré dans au moins un exemple."""
    exemples = exemples[:_EXEMPLES_MAX]
    return [
        _regler(champ, ici)
        for champ in champs
        if (ici := [e for e in exemples if _montre(champ, e)])
    ]


def _regler(champ: ChampAttendu, exemples: Sequence[Exemple]) -> Reglage:
    nu = champ.model_copy(update=_vide())
    montrees = [_lire(nu, e) for e in exemples]
    complets = dict(_candidats(nu, exemples, montrees))
    notes, justes = dict.fromkeys(complets, 0), dict.fromkeys(complets, 0)
    plusieurs = len(exemples) > 1
    for rang, exemple in enumerate(exemples):
        autres = [i for i in range(len(exemples)) if i != rang or not plusieurs]
        essais = _candidats(nu, [exemples[i] for i in autres], [montrees[i] for i in autres])
        for nom, essai in essais:
            if nom in notes:
                note = essayer(essai, exemple, montrees[rang])
                notes[nom] += note
                justes[nom] += note > 0
    # À égalité, le premier : c'est le plus simple à comprendre et à corriger.
    meilleur = max(complets, key=lambda n: (notes[n], justes[n]), default="")
    if not meilleur or not justes[meilleur]:
        return Reglage(champ, "", 0, len(exemples) if plusieurs else 0)
    return Reglage(
        complets[meilleur],
        meilleur,
        justes[meilleur] if plusieurs else 0,
        len(exemples) if plusieurs else 0,
    )


def _vide() -> dict[str, object]:
    return {nom: ChampAttendu.model_fields[nom].get_default() for nom in _REGLES}


def _montre(champ: ChampAttendu, exemple: Exemple) -> bool:
    voulus = exemple.places.get(champ.cle, ())
    return any(m.id in voulus for p in exemple.pages for m in p.mots)


def _lire(champ: ChampAttendu, exemple: Exemple) -> Proposition:
    lue = proposer(exemple.pages, exemple.places[champ.cle], champ.genre)
    assert lue is not None
    return lue


def essayer(essai: ChampAttendu, exemple: Exemple, attendue: Proposition) -> int:
    """2 : juste. 1 : juste, avec un doute. 0 : vide. Une valeur fausse coûte plus qu'un vide."""
    attendu = TypeAttendu(code="essai", nom="Essai", champs=[essai])
    lu = ExtracteurRegles().extraire(exemple.pages, attendu)[0]
    if lu.valeur is None:
        return 0
    if simplifier(lu.valeur) == simplifier(attendue.valeur or attendue.texte):
        return 2 if lu.raison in (None, attendue.raison) else 1
    return -2 if lu.raison is None else 0


def _candidats(
    nu: ChampAttendu, exemples: Sequence[Exemple], lues: Sequence[Proposition]
) -> Iterator[tuple[str, ChampAttendu]]:
    """Du plus simple au plus précis."""
    libelles = list(dict.fromkeys(p.libelle for p in lues if p.libelle))[:_LIBELLES_MAX]
    cotes = {p.cote for p in lues if p.libelle}
    forme = _forme(nu.genre, [p.valeur or p.texte for p in lues])
    par_libelle = {"libelles": libelles, "cote": cotes.pop() if len(cotes) == 1 else "auto"}
    if libelles:
        yield "Libellé", nu.model_copy(update=par_libelle)
        if forme:
            yield "Libellé et forme", nu.model_copy(update=par_libelle | {"forme": forme})
    recherche = _recherche(nu.genre, forme)
    voisins = proposer_reperes(nu.cle, exemples) if recherche else []
    if recherche and voisins:
        conseille = next(v.repere for v in voisins if v.conseille)
        for nom, reperes in (
            ("Repère", [conseille]),
            ("Tous les repères", [v.repere for v in voisins]),
        ):
            regles = {"reperes": reperes, "recherches": [recherche], "choix": "proche"}
            yield nom, ChampAttendu.model_validate(nu.model_dump() | _brut(regles))
    if zone := _zone(nu, exemples, forme):
        yield "Zone qui suit un repère", zone


def _brut(regles: Mapping[str, object]) -> dict[str, object]:
    reperes = regles["reperes"]
    assert isinstance(reperes, list)
    return {**regles, "reperes": [r.model_dump() for r in reperes]}


def _recherche(genre: GenreChamp, forme: str) -> dict[str, object] | None:
    if genre is GenreChamp.DATE:
        return {"sorte": "date"}
    if genre is GenreChamp.MONTANT:
        return {"sorte": "montant"}
    return {"sorte": "motif", "motif": forme} if forme else None


def _forme(genre: GenreChamp, valeurs: Sequence[str]) -> str:
    return motif_commun(valeurs) if genre is GenreChamp.NUMERO else ""


_SORTES = (("\\d", str.isdigit), ("[A-Z]", str.isupper), ("[a-z]", str.islower))


def motif_commun(valeurs: Sequence[str]) -> str:
    """« FA-2026-0001 » et « FA-2026-12 » donnent `[A-Z]{2}-\\d{4}-\\d{2,4}`. Vide sans accord."""
    suites = [
        [(sorte, len(list(signes))) for sorte, signes in groupby(v.strip(), _sorte)]
        for v in valeurs
    ]
    sortes = {tuple(s for s, _ in suite) for suite in suites}
    if len(sortes) != 1 or not any(s == "\\d" for s in next(iter(sortes))):
        return ""
    morceaux = []
    for places in zip(*suites, strict=True):
        tailles = [n for _, n in places]
        mini, maxi = min(tailles), max(tailles)
        nombre = (
            "" if mini == maxi == 1 else f"{{{mini}}}" if mini == maxi else f"{{{mini},{maxi}}}"
        )
        morceaux.append(places[0][0] + (nombre if maxi > 1 else ""))
    return "".join(morceaux)


def _sorte(signe: str) -> str:
    return next((nom for nom, est in _SORTES if signe.isascii() and est(signe)), re.escape(signe))


def _zone(nu: ChampAttendu, exemples: Sequence[Exemple], forme: str) -> ChampAttendu | None:
    """Le cadre de la valeur, déplacé comme le texte voisin le plus sûr."""
    page, mots = next(
        (p, ici)
        for p in exemples[0].pages
        if (ici := [m for m in p.mots if m.id in exemples[0].places[nu.cle]])
    )
    gauche, haut, droite, bas = boite(mots)
    zone: Position = (
        max(0.0, gauche - _MARGE_X),
        max(0.0, haut - _MARGE_Y),
        min(1.0, droite + _MARGE_X),
        min(1.0, bas + _MARGE_Y),
    )
    ancres = proposer_ancres(page, zone, [e.pages for e in exemples[1:]])
    if not ancres:
        return None
    return nu.model_copy(
        update={"zone": zone, "ancre": ancres[0], "secours": ancres[1:4], "forme": forme}
    )


def detecter(pages: Sequence[Page], pris: Sequence[str] = ()) -> list[Detecte]:
    """Dates, montants et numéros imprimés près d'un libellé qui suffit à les retrouver.

    `pris` : mots déjà montrés par une personne. Les lignes d'un tableau n'ont pas de libellé.
    """
    feuille, deja = Feuille(pages), set(pris)
    trouves: list[Detecte] = []
    noms: set[str] = set()
    places = [p for sorte in ("date", "montant", "code") for p in feuille.places[sorte]]
    for place in places:
        if len(trouves) == _CHAMPS_MAX:
            break
        page = pages[place.page]
        mots = _dans_l_ordre(page, place.mots)
        genre = deviner(place.texte.strip(" :"), page.langue)
        if deja & set(place.mots) or genre is GenreChamp.TEXTE:
            continue
        lue = proposer(pages, place.mots, genre)
        if lue is None or not lue.libelle or lue.valeur is None:
            continue
        nom = lue.libelle.strip(" :.").capitalize()
        if simplifier(nom) in noms or not mots:
            continue
        noms.add(simplifier(nom))
        deja |= set(lue.mots)
        trouves.append(Detecte(nom, page.numero, lue))
    ordre = {m.id: (p.numero, m.position[1], m.position[0]) for p in pages for m in p.mots}
    return sorted(trouves, key=lambda d: ordre[d.proposition.mots[0]])


def _dans_l_ordre(page: Page, voulus: Sequence[str]) -> list[Mot]:
    return [m for m in page.mots if m.id in voulus]
