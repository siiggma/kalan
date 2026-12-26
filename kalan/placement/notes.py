"""Réunit les techniques pour un document : chaque place possible de chaque champ reçoit ses notes.

L'ordre des notes est celui que l'empilement a appris. Le changer demande de le réentraîner.
"""

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from functools import cached_property

from kalan.extraction.conversion import convertir
from kalan.extraction.regles import isoler
from kalan.placement import affectation, alignement, contexte, graphe, relations, student
from kalan.placement.feuille import SORTES, Feuille, Place, Possible, possibles
from kalan.placement.graphe import Graphe
from kalan.placement.signes import Chaine
from kalan.placement.student import Montre, Repere
from kalan.texte import ressemblance
from kalan.types import Calcul, ChampAttendu, TypeAttendu
from kalan.valeurs import GenreChamp

NOMS = (
    "student", "libelle", "a_un_libelle", "graphe", "graphe_relatif", "ecart", "rang",
    "rang_graphe", "calcul", "hongrois", "forme", "reperes", "exemples", "page",
    "calcul_trouve", "date", "montant", "code", "texte",
    "alignement", "signes", "contexte", "contexte_relatif", "relations",
)  # fmt: skip
_ABSENT = -12.0
_SEUIL = -8.0
"""En dessous, une place est trop loin de celle apprise."""
_LIBELLE = 5.0
_GRAPHE = 3.0
_CALCUL = 4.0
_ESSAYEES = 12
_ESSAYEES_GRAPHE = 6
_REPERES_COMPTES = 20
_TAXE_MAXIMALE = Decimal("0.35")

Mots = tuple[str, ...]


@dataclass(frozen=True)
class Exemple:
    feuille: Feuille
    places: Mapping[str, Place]
    """Place montrée, pour chaque champ."""


@dataclass(frozen=True)
class Notee:
    place: Place
    notes: tuple[float, ...]


@dataclass
class _Champ:
    demande: ChampAttendu
    montres: list[Montre]
    reperes: list[Repere]
    places: list[Possible]
    student: dict[Mots, float]
    libelles: dict[Mots, float]
    graphe: dict[Mots, float]
    total: dict[Mots, float]
    """Repères, libellé et forme réunis."""
    ordre: list[Possible] = field(default_factory=list)

    def valeur(self, place: Place) -> str | None:
        texte = isoler(self.demande.genre, place.texte)
        return convertir(self.demande.model_copy(update={"forme": ""}), texte, "fr")[0]


@dataclass
class Atelier:
    """Garde les calculs longs : un graphe sert à tous les champs."""

    feuille: Feuille
    exemples: Sequence[Exemple]
    attendu: TypeAttendu

    @cached_property
    def _graphe(self) -> Graphe:
        return graphe.tracer(self.feuille)

    @cached_property
    def _ressemblances(self) -> list[graphe._Tableau]:
        return [graphe.ressemblances(graphe.tracer(e.feuille), self._graphe) for e in self.exemples]

    @cached_property
    def champs(self) -> dict[str, _Champ]:
        if not self.feuille.morceaux:
            return {}
        lus = (self._preparer(c) for c in self.attendu.champs if c.genre in SORTES)
        return {c.demande.cle: c for c in lus if c is not None and c.places}

    def _preparer(self, demande: ChampAttendu) -> _Champ | None:
        utiles = [
            (rang, e.places[demande.cle])
            for rang, e in enumerate(self.exemples)
            if demande.cle in e.places
        ]
        if not utiles or demande.manuscrit:
            return None
        montres = [Montre(self.exemples[rang].feuille, place) for rang, place in utiles]
        reperes = student.apprendre(montres)
        debuts = {m.feuille.debut(m.place) for m in montres} - {""}
        places = possibles(self.feuille, demande, [m.place for m in montres], debuts)
        notes = student.noter(self.feuille, reperes, places)
        attendus = [m.feuille.libelle(m.place) for m in montres]
        libelles = {p.place.mots: self._accord(p.place, attendus) for p in places}
        par_libelle = demande.genre is not GenreChamp.TEXTE and all(attendus)
        total = {
            p.place.mots: notes.get(p.place.mots, _ABSENT)
            - p.penalite
            - (_LIBELLE * (1 - libelles[p.place.mots]) if par_libelle and notes else 0)
            for p in places
        }
        lu = _Champ(
            demande, montres, reperes, places, notes, libelles, self._noter_graphe(utiles, places),
            total,
        )  # fmt: skip
        lu.ordre = sorted(places, key=lambda p: -total[p.place.mots])
        return lu

    def _accord(self, place: Place, attendus: Sequence[str]) -> float:
        lu = self.feuille.libelle(place)
        return max(ressemblance(lu, a) for a in attendus) if lu else 0.0

    def _noter_graphe(
        self, utiles: Sequence[tuple[int, Place]], places: Sequence[Possible]
    ) -> dict[Mots, float]:
        lignes = [
            self._ressemblances[rang][self.exemples[rang].feuille.porteur(place)]
            for rang, place in utiles
        ]
        porteurs: dict[Mots, float] = {}
        for p in places:
            colonne = self.feuille.porteur(p.place)
            porteurs[p.place.mots] = float(sum(x[colonne] for x in lignes) / len(lignes))
        return porteurs

    # Les champs ensemble

    @cached_property
    def calcules(self) -> dict[str, Place]:
        """Montants qui respectent un contrôle comme HT + TVA = TTC."""
        trouves: dict[str, Place] = {}
        for regle in self.attendu.controles:
            if isinstance(regle, Calcul) and len(regle.plus) == 2 and not regle.moins:
                trouves |= self._calculer(regle)
        return trouves

    def _calculer(self, regle: Calcul) -> dict[str, Place]:
        cles = [*regle.plus, regle.total]
        champs = [self.champs.get(c) for c in cles]
        if len(set(cles)) != 3 or not all(
            c and c.demande.genre is GenreChamp.MONTANT for c in champs
        ):
            return {}
        base, taxe, total = (self._montants(c) for c in champs if c)
        meilleur: tuple[float, dict[str, Place]] | None = None
        for note_b, b, x in base:
            for note_t, t, z in total:
                if b.mots == t.mots or b.page != t.page or z <= 0:
                    continue
                for note_y, y, montant in taxe:
                    if y.mots in (b.mots, t.mots) or not _juste(regle, x, montant, z):
                        continue
                    if not (b.y <= y.y + 0.004 <= t.y + 0.008):
                        continue
                    note = note_b + note_y + note_t
                    if meilleur is None or note > meilleur[0]:
                        meilleur = note, dict(zip(cles, (b, y, t), strict=True))
        if meilleur is None:
            meilleur = self._plusieurs_taxes(regle, base, total)
        return meilleur[1] if meilleur else {}

    def _montants(self, champ: _Champ) -> list[tuple[float, Place, Decimal]]:
        lus = []
        for p in champ.ordre[:_ESSAYEES]:
            note = champ.total[p.place.mots]
            valeur = champ.valeur(p.place) if note > _SEUIL - 3 else None
            if valeur is not None:
                lus.append((note, p.place, Decimal(valeur)))
        return lus

    def _plusieurs_taxes(
        self,
        regle: Calcul,
        base: Sequence[tuple[float, Place, Decimal]],
        total: Sequence[tuple[float, Place, Decimal]],
    ) -> tuple[float, dict[str, Place]] | None:
        """Une ligne par taux : leur somme relie HT et TTC. La taxe est calculée plus tard."""
        champ = self.champs[regle.plus[1]]
        debuts = {_lettres(m.feuille.libelle(m.place)) for m in champ.montres} - {""}
        meilleur: tuple[float, dict[str, Place]] | None = None
        for note_b, b, x in base:
            for note_t, t, z in total:
                if b.page != t.page or b.y >= t.y:
                    continue
                lignes: dict[float, Decimal] = {}
                for p in self.feuille.places["montant"]:
                    entre = p.page == b.page and b.y < p.y < t.y and abs(p.x1 - t.x1) < 0.02
                    if entre and any(self.feuille.libelle(p).startswith(d) for d in debuts):
                        lignes[round(p.y, 3)] = _decimal(champ.valeur(p))
                juste = abs(x + sum(lignes.values()) - z) <= max(Decimal(1), regle.tolerance)
                note = note_b + note_t
                if len(lignes) > 1 and juste and (meilleur is None or note > meilleur[0]):
                    meilleur = note, {regle.plus[0]: b, regle.total: t}
        return meilleur

    @cached_property
    def affectees(self) -> dict[str, Place]:
        """Une place par champ, avec le graphe de la page (algorithme hongrois)."""
        choix = {
            cle: [(p.place, -note) for p, note in self._avec_graphe(champ) if note > _SEUIL]
            for cle, champ in self.champs.items()
        }
        return repartir(choix, -_SEUIL)

    def _avec_graphe(self, champ: _Champ) -> list[tuple[Possible, float]]:
        haut = max([0.25, *champ.graphe.values()])
        notes = [
            (
                p,
                (champ.total[p.place.mots] if champ.student else -5.0)
                + _GRAPHE * math.log(max(champ.graphe[p.place.mots], 0.02) / haut),
            )
            for p in champ.places
        ]
        return sorted(notes, key=lambda x: -x[1])[:_ESSAYEES]

    # Les techniques ajoutées en second

    @cached_property
    def _rangs(self) -> dict[int, int]:
        return {morceau: rang for rang, morceau in enumerate(self.feuille.ordre_de_lecture)}

    @cached_property
    def _attendus(self) -> list[alignement._Tableau]:
        return [alignement.positions(e.feuille, self.feuille) for e in self.exemples]

    def _aligner(self, cle: str, places: Sequence[Place]) -> list[float]:
        """0 si la place est là où l'alignement l'attend, puis de moins en moins."""
        attendus = [
            self._attendus[rang][e.feuille.porteur(e.places[cle])]
            for rang, e in enumerate(self.exemples)
            if cle in e.places
        ]
        connus = [float(a) for a in attendus if not math.isnan(a)]
        if not connus:
            return [_ABSENT] * len(places)
        ici = [self._rangs[self.feuille.porteur(p)] for p in places]
        return [-sum(math.log1p(abs(r - a)) for a in connus) / len(connus) for r in ici]

    def _entourer(self, champ: _Champ, places: Sequence[Place]) -> list[float]:
        vus = [contexte.entourer(self.feuille, p) for p in places]
        return contexte.comparer(
            vus, [contexte.entourer(m.feuille, m.place) for m in champ.montres]
        )

    @cached_property
    def _relations(self) -> dict[tuple[str, Mots], float]:
        choix = {
            cle: [(p.place, champ.total[p.place.mots]) for p in self._retenues(champ)]
            for cle, champ in self.champs.items()
        }
        avis = relations.accorder(choix, [e.places for e in self.exemples])
        return {
            (cle, place.mots): note
            for cle, notes in avis.items()
            for (place, _), note in zip(choix[cle], notes, strict=True)
        }

    def _retenues(self, champ: _Champ) -> list[Possible]:
        """Les meilleures places, d'après les repères ou d'après le graphe."""
        par_graphe = sorted(champ.ordre, key=lambda p: -champ.graphe[p.place.mots])
        gardees = {p.place.mots for p in par_graphe[:_ESSAYEES_GRAPHE]}
        return [
            p for rang, p in enumerate(champ.ordre) if rang < _ESSAYEES or p.place.mots in gardees
        ]

    def notees(self) -> dict[str, list[Notee]]:
        return {cle: self._noter(champ) for cle, champ in self.champs.items()}

    def _noter(self, champ: _Champ) -> list[Notee]:
        cle, demande = champ.demande.cle, champ.demande
        par_graphe = sorted(champ.ordre, key=lambda p: -champ.graphe[p.place.mots])
        rangs = {p.place.mots: rang for rang, p in enumerate(par_graphe)}
        haut = max(champ.graphe.values())
        premiere = champ.total[champ.ordre[0].place.mots]
        seconde = champ.total[champ.ordre[1].place.mots] if len(champ.ordre) > 1 else -14.0
        reperes = min(
            _REPERES_COMPTES, sum(bool(self.feuille.retrouver(r.texte)) for r in champ.reperes)
        )
        calcule, affectee = self.calcules.get(cle), self.affectees.get(cle)
        sorte = SORTES[demande.genre]
        retenues = self._retenues(champ)
        places = [p.place for p in retenues]
        alignees = self._aligner(cle, places)
        contextes = self._entourer(champ, places)
        proche = max(contextes)
        chaine = Chaine(m.place.texte for m in champ.montres)
        ordre = {p.place.mots: rang for rang, p in enumerate(champ.ordre)}
        notees = []
        for p, alignee, autour in zip(retenues, alignees, contextes, strict=True):
            mots = p.place.mots
            rang = ordre[mots]
            note = champ.graphe[mots]
            notes = (
                champ.student.get(mots, _ABSENT),
                champ.libelles[mots],
                bool(self.feuille.libelle(p.place)),
                note,
                math.log(max(note, 0.02) / max(haut, 0.02)),
                champ.total[mots] - (premiere if rang else seconde),
                rang,
                rangs[mots],
                calcule is not None and calcule.mots == mots,
                affectee is not None and affectee.mots == mots,
                p.penalite,
                reperes,
                len(champ.montres),
                p.place.page - (len(self.feuille.pages) - 1),
                bool(self.calcules),
                *(sorte == x for x in ("date", "montant", "code", "texte")),
                alignee,
                chaine.noter(p.place.texte),
                autour,
                autour - proche,
                self._relations[cle, mots],
            )
            notees.append(Notee(p.place, tuple(float(x) for x in notes)))
        return notees


def repartir(
    choix: Mapping[str, Sequence[tuple[Place, float]]], abandon: float
) -> dict[str, Place]:
    """La meilleure répartition des places entre les champs. `abandon` : coût d'un champ vide."""
    cases = _cases([p for places in choix.values() for p, _ in places])
    colonnes = max(cases.values(), default=-1) + 1
    cles = list(choix)
    couts = [[1e3] * (colonnes + len(cles)) for _ in cles]
    gardees: dict[tuple[int, int], Place] = {}
    for rang, cle in enumerate(cles):
        couts[rang][colonnes + rang] = abandon
        for place, cout in choix[cle]:
            case = cases[place.mots]
            if cout < couts[rang][case]:
                couts[rang][case] = cout
                gardees[rang, case] = place
    return {
        cles[rang]: gardees[rang, case]
        for rang, case in enumerate(affectation.affecter(couts))
        if (rang, case) in gardees
    }


def _cases(places: Sequence[Place]) -> dict[Mots, int]:
    """Deux lectures qui se chevauchent occupent la même case."""
    cases: dict[Mots, int] = {}
    case, fin = -1, (-1, 0.0, 0.0)
    uniques = {p.mots: p for p in places}.values()
    for p in sorted(uniques, key=lambda p: (p.page, round(p.y, 2), p.x0)):
        if p.page != fin[0] or abs(p.y - fin[1]) > 0.006 or p.x0 >= fin[2] - 0.002:
            case, fin = case + 1, (p.page, p.y, p.x1)
        else:
            fin = (fin[0], fin[1], max(fin[2], p.x1))
        cases[p.mots] = case
    return cases


def _juste(regle: Calcul, base: Decimal, taxe: Decimal, total: Decimal) -> bool:
    entiers = all(x == x.to_integral_value() for x in (base, taxe, total))
    ecart = max(regle.tolerance, Decimal(1) if entiers else Decimal("0.05"))
    if regle.taux and not 0 <= taxe <= _TAXE_MAXIMALE * base:
        return False
    return abs(base + taxe - total) <= ecart


def _decimal(valeur: str | None) -> Decimal:
    try:
        return Decimal(valeur or 0)
    except InvalidOperation:
        return Decimal(0)


def _lettres(libelle: str) -> str:
    """« tva18 » donne « tva » : le taux change d'une ligne à l'autre."""
    return libelle.rstrip("0123456789")
