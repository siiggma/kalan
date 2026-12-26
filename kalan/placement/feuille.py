"""Ce que les calculs de place voient d'un document : des morceaux de ligne et des places possibles.

Les distances sont en largeurs de page, en largeur comme en hauteur : un format plus long ne change
donc pas une distance.
"""

import re
from collections import defaultdict
from collections.abc import Sequence, Set
from dataclasses import dataclass, field
from functools import cached_property
from typing import Literal

from kalan.modeles import Page
from kalan.texte import ressemblance, simplifier
from kalan.types import ChampAttendu
from kalan.valeurs import GenreChamp

Sorte = Literal["date", "montant", "code", "texte"]
SORTES: dict[GenreChamp, Sorte] = {
    GenreChamp.DATE: "date",
    GenreChamp.MONTANT: "montant",
    GenreChamp.NUMERO: "code",
    GenreChamp.TEXTE: "texte",
}
_MOTS_MAX = 7
_MOTS_CODE = 3
_ESPACE_MIN = 0.008
_DATE = re.compile(r"\d{1,2}[/.\-]\d{1,2}[/.\-]\d{2,4}$")
_MONNAIE = re.compile(r"\s*(?:F ?CFA|XOF|XAF|EUR|USD|€|\$|F)$", re.I)
_MONTANT = re.compile(r"-?\d{1,3}(?:[ .\u202f\u00a0]?\d{3})*(?:[.,]\d{1,2})?|-?\d+")


def compact(texte: str) -> str:
    """Lettres et chiffres seulement, sans accent : « N° facture : » donne « nfacture »."""
    return "".join(c for c in simplifier(texte) if c.isascii() and c.isalnum())


@dataclass(frozen=True, eq=False)
class Place:
    """Mots qui se suivent sur une ligne : un repère, ou une valeur possible."""

    texte: str
    compact: str
    page: int
    """Rang de la page, à partir de 0."""
    x0: float
    y0: float
    x1: float
    y1: float
    mots: tuple[str, ...]

    @property
    def y(self) -> float:
        return (self.y0 + self.y1) / 2

    @property
    def hauteur(self) -> float:
        return self.y1 - self.y0

    def contient(self, autre: "Place") -> bool:
        return self.page == autre.page and set(autre.mots) <= set(self.mots)


@dataclass(frozen=True)
class _Mot:
    id: str
    texte: str
    x0: float
    y0: float
    x1: float
    y1: float


def _reunir(mots: Sequence[_Mot], page: int) -> Place:
    texte = " ".join(m.texte for m in mots)
    return Place(
        texte,
        compact(texte),
        page,
        min(m.x0 for m in mots),
        min(m.y0 for m in mots),
        max(m.x1 for m in mots),
        max(m.y1 for m in mots),
        tuple(m.id for m in mots),
    )


@dataclass(eq=False)
class Feuille:
    """Un document entier, vu par les calculs de place."""

    pages: Sequence[Page]
    _libelles: dict[tuple[str, ...], str] = field(default_factory=dict)

    @cached_property
    def _lignes(self) -> list[tuple[int, list[_Mot]]]:
        return [(rang, x) for rang, page in enumerate(self.pages) for x in _morceaux(page)]

    @cached_property
    def morceaux(self) -> list[Place]:
        return [_reunir(mots, rang) for rang, mots in self._lignes]

    @cached_property
    def _porteurs(self) -> dict[str, int]:
        return {mot: rang for rang, m in enumerate(self.morceaux) for mot in m.mots}

    def porteur(self, place: Place) -> int:
        """Rang du morceau qui contient cette place."""
        return self._porteurs[place.mots[0]]

    @cached_property
    def ordre_de_lecture(self) -> list[int]:
        """Rangs des morceaux : page après page, ligne après ligne, de gauche à droite."""
        restants = sorted(
            range(len(self.morceaux)), key=lambda i: (self.morceaux[i].page, self.morceaux[i].y)
        )
        lignes: list[list[int]] = []
        for rang in restants:
            m = self.morceaux[rang]
            if lignes:
                debut = self.morceaux[lignes[-1][0]]
                if m.page == debut.page and m.y - debut.y < 0.5 * debut.hauteur:
                    lignes[-1].append(rang)
                    continue
            lignes.append([rang])
        return [i for ligne in lignes for i in sorted(ligne, key=lambda i: self.morceaux[i].x0)]

    @cached_property
    def reperes(self) -> dict[str, list[Place]]:
        """Textes imprimés, surtout en lettres : les autres changent d'un document à l'autre."""
        trouves: dict[str, list[Place]] = defaultdict(list)
        for m in self.morceaux:
            lettres = sum(c.isalpha() for c in m.compact)
            if len(m.compact) >= 3 and lettres >= 0.6 * len(m.compact):
                trouves[m.compact].append(m)
        return dict(trouves)

    @cached_property
    def places(self) -> dict[Sorte, list[Place]]:
        trouvees: dict[Sorte, list[Place]] = {"date": [], "montant": [], "code": [], "texte": []}
        for rang, mots in self._lignes:
            trouvees["texte"].append(_reunir(mots, rang))
            montants: list[Place] = []
            for debut in range(len(mots)):
                for fin in range(debut + 1, min(len(mots), debut + _MOTS_MAX) + 1):
                    place = _reunir(mots[debut:fin], rang)
                    texte = place.texte.lstrip(":").strip()
                    if _DATE.match(texte):
                        trouvees["date"].append(place)
                    if texte.startswith("(") or not any(c.isdigit() for c in texte):
                        continue
                    if _MONTANT.fullmatch(_MONNAIE.sub("", texte)):
                        montants.append(place)
                    if fin - debut <= _MOTS_CODE:
                        trouvees["code"].append(place)
            # « 250,00 » n'est pas une réponse quand « 1 250,00 » est écrit.
            trouvees["montant"] += [
                m for m in montants if not any(o is not m and o.contient(m) for o in montants)
            ]
        return trouvees

    def montree(self, mots: Sequence[str]) -> Place | None:
        """La place que forment ces mots, choisis par une personne."""
        voulus = set(mots)
        for rang, page in enumerate(self.pages):
            choisis = [m for m in _mots(page) if m.id in voulus]
            if choisis:
                return _reunir(sorted(choisis, key=lambda m: (round(m.y0, 2), m.x0)), rang)
        return None

    def debut(self, place: Place) -> str:
        """Texte du même morceau, avant cette place : « Client : » dans « Client : Essai »."""
        morceau = self.morceaux[self.porteur(place)]
        if place.mots[0] not in morceau.mots:
            return ""
        rang = morceau.mots.index(place.mots[0])
        return compact(" ".join(morceau.texte.split(" ")[:rang])) if rang else ""

    def suites(self, debuts: Set[str]) -> list[Place]:
        """Ce qui suit l'un de ces débuts dans son morceau."""
        trouvees = []
        for rang, mots in self._lignes:
            for fin in range(1, len(mots)):
                if compact(" ".join(m.texte for m in mots[:fin])) in debuts:
                    suite = mots[fin:]
                    if compact(suite[0].texte):
                        trouvees.append(_reunir(suite, rang))
                        break
        return trouvees

    def libelle(self, place: Place) -> str:
        """Texte imprimé sur la même ligne, juste à gauche."""
        if place.mots not in self._libelles:
            gauche = [
                m
                for m in self.morceaux
                if m.page == place.page
                and m.x1 <= place.x0 + 0.004
                and abs(m.y - place.y) < 0.225 * (m.hauteur + place.hauteur) + 0.004
                and sum(c.isalpha() for c in m.compact) >= 2
            ]
            proche = max(gauche, key=lambda m: m.x1, default=None)
            self._libelles[place.mots] = proche.compact if proche else ""
        return self._libelles[place.mots]

    def retrouver(self, texte: str) -> list[tuple[Place, float]]:
        """Ce repère dans la page, même mal lu, avec sa ressemblance (distance de Levenshtein)."""
        exacts = self.reperes.get(texte)
        if exacts or len(texte) < 4:
            return [(m, 1.0) for m in exacts or ()]
        trouves: list[tuple[Place, float]] = []
        for autre, places in self.reperes.items():
            if abs(len(autre) - len(texte)) <= max(1, 0.2 * len(texte)):
                note = ressemblance(autre, texte)
                if note >= 0.8:
                    trouves += [(m, note) for m in places]
            elif autre.startswith(texte) and len(texte) >= 6:
                # Le libellé et sa valeur sont dans le même morceau.
                trouves += [(m, 0.9) for m in places]
        return trouves


def _mots(page: Page) -> list[_Mot]:
    rapport = page.hauteur / page.largeur if page.largeur else 1.0
    return [
        _Mot(m.id, m.texte, x0, y0 * rapport, x1, y1 * rapport)
        for m in page.mots
        if m.texte.strip() and not m.manuscrit
        for x0, y0, x1, y1 in [m.position]
    ]


def _morceaux(page: Page) -> list[list[_Mot]]:
    """Mots séparés par une espace normale. Un grand blanc commence un autre morceau."""
    groupes: list[list[_Mot]] = []
    for mot in sorted(_mots(page), key=lambda m: m.x0):
        meilleur: tuple[float, list[_Mot]] | None = None
        hauteur = mot.y1 - mot.y0
        for groupe in groupes:
            avant = groupe[-1]
            commun = min(avant.y1, mot.y1) - max(avant.y0, mot.y0)
            espace = mot.x0 - avant.x1
            if (
                commun > 0.5 * min(avant.y1 - avant.y0, hauteur)
                and -0.02 < espace < max(avant.y1 - avant.y0, hauteur, _ESPACE_MIN)
                and (meilleur is None or espace < meilleur[0])
            ):
                meilleur = espace, groupe
        if meilleur:
            meilleur[1].append(mot)
        else:
            groupes.append([mot])
    return groupes


def dessin(texte: str) -> str:
    """« FAC-2026/12 » donne « A-9/9 » : la forme d'un numéro, sans sa longueur."""
    signes = "".join("9" if c.isdigit() else "A" if c.isalpha() else c for c in texte)
    return re.sub(r"(9|A)\1+", r"\1", "".join(signes.split()))


@dataclass(frozen=True)
class Possible:
    place: Place
    penalite: float = 0.0
    """Un numéro dont la forme a changé, souvent à cause d'une lettre mal lue."""


def possibles(
    feuille: Feuille,
    champ: ChampAttendu,
    montrees: Sequence[Place],
    debuts: Set[str] = frozenset(),
) -> list[Possible]:
    """Toutes les places qui peuvent contenir ce champ, d'après son format et les exemples.

    `debuts` : libellés imprimés dans le même morceau que la valeur, dans les exemples.
    """
    sorte = SORTES[champ.genre]
    places = feuille.places[sorte]
    if sorte == "texte":
        places = [*places, *feuille.suites(debuts)] if debuts else places
        return [
            Possible(p)
            for p in places
            if sum(c.isalpha() for c in p.compact) >= 0.6 * max(1, len(p.compact))
        ]
    if sorte != "code":
        return [Possible(p) for p in places]
    dessins = {dessin(m.texte) for m in montrees}
    tailles = [len(m.compact) for m in montrees]
    trouves = []
    for p in places:
        forme, taille = dessin(p.texte), len(p.compact)
        if forme in dessins:
            trouves.append(Possible(p))
            continue
        chiffres = sum(c.isdigit() for c in p.compact)
        if not min(tailles) - 1 <= taille <= max(tailles) + 1 or chiffres < 0.5 * taille - 1:
            continue
        note = max(ressemblance(forme, d) for d in dessins)
        if note >= 0.5:
            trouves.append(Possible(p, 1.5 + 4 * (1 - note)))
    return trouves
