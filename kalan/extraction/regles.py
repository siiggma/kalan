"""Extraction par libellés : la valeur est à droite du libellé, ou juste en dessous.

Les scores sont des ordres de grandeur choisis à la main. Ils seront ajustés avec le jeu de test.
"""

import re
from collections.abc import Iterable, Iterator, Sequence, Set
from dataclasses import dataclass, replace
from decimal import Decimal
from itertools import pairwise, product

import regex

from kalan.extraction import blocs, dates, groupes, images, recherche, reperes
from kalan.extraction.candidat import DOUTE, Candidat, Lues
from kalan.extraction.conversion import DELAI, convertir, respecte
from kalan.extraction.juge import Juge
from kalan.extraction.zone import dans_la_zone, dedans, exclue, pages_voulues, restreindre
from kalan.manuscrit import A_LIRE
from kalan.modeles import Champ, Mot, Page, Position
from kalan.texte import Ligne, assembler, lignes, occurrences, ressemble, simplifier
from kalan.types import (
    ChampAttendu,
    ParCase,
    ParCodeBarres,
    ParGroupe,
    ParLibelle,
    ParParagraphe,
    ParSignature,
    Recherche,
    TypeAttendu,
)
from kalan.valeurs import GenreChamp

_A_DROITE, _EN_DESSOUS = 0.95, 0.85
_TITRE = 0.92
"""En dessous d'un libellé seul dans sa case, comme « Facturé à », et aligné avec lui."""
_AILLEURS = 0.95
"""À gauche ou au-dessus : la personne a réglé cette place elle-même."""
_DANS_LA_ZONE = 0.85
_LIBELLE_MAL_LU = 0.8
_PAR_RECHERCHE = 0.92
LOIN_DU_REPERE = "Valeur un peu loin de sa place habituelle, à confirmer"
SANS_REPONSE = "Aucune recherche ne donne de valeur"
PLUSIEURS = "Plusieurs valeurs possibles dans le document"
SANS_LIBELLE = "Libellé introuvable : valeur lue dans la zone, à confirmer"
DEPASSE = "Le texte continue après le cadre : agrandissez-le, ou confirmez"
_LIGNES_VOISINES = 2
_LOIN = 15.0
"""En hauteurs de libellé. Plus loin, « en dessous » ne veut plus rien dire."""
_DECALE = 3.0
"""En hauteurs de libellé, entre les bords d'un libellé et d'une valeur mal alignés."""
_ELOIGNEE = 0.8
_INTERLIGNE = 1.2
"""En hauteurs de mot, entre les deux lignes d'un même libellé."""

MOTIFS = {
    GenreChamp.NUMERO: r"[^\W_](?:[\w/.\-]*[^\W_])?",
    # Un taux comme « 18 % » n'est pas un montant, ni le jour d'une date comme « 24/12/2026 ».
    GenreChamp.MONTANT: r"(?<![\w.,/])[+-]?"
    # « 1187 700 » ou « 10 442740 » : l'OCR a perdu une espace. Le nombre est pris en entier.
    r"(?:(?=[ \d]*\d{4})\d{1,6}(?:[ \u202f\u00a0]\d{3,6})+(?:[.,]\d{1,2})?(?!\d| \d)"
    r"|\d{1,3}(?:[ .,\u202f\u00a0']\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,3})?)"
    r"(?![\w/]|[.,]\d| ?%)",
    GenreChamp.OUI_NON: r"(?<!\w)(?:oui|non|yes|no)(?!\w)",
}
_MOTIF_MONTANT = MOTIFS[GenreChamp.MONTANT]
_MOT = re.compile(r"[^\W_]+")
_MONNAIE = re.compile(r"[€$£]|(?<![^\W\d_])(?:F ?CFA|XOF|XAF|EUR|USD)(?!\w)", re.I)
# « N°12 », et « Pièce:A12 » quand le libellé est collé au numéro.
_PREFIXE = re.compile(r"^(?:[^\W\d_]+\s*:\s*)?(?:n[°ºo]\s*)*(?=\w*\d)", re.I)
_ARTICLE = re.compile(r"\bart(?:icle)?\s*[.:]?\s*$")
_AUTRES_DATES = {
    *"echeance limite paiement livraison commande due delivery order expiration".split(),
    *"reglement prestation naissance".split(),
}
_IDENTIFIANTS = {*"identifiant id numero no n code reference ref matricule".split()}
_MOTS_AVANT = 3
# « N° : » et « Total TTC (FCFA) » : le signe et la précision ne font pas partie de la valeur.
_LIAISON = re.compile(r"(?:[\s:=.–—_*°º]|-(?!\d)|\([^()\d\t]*\))*")
# « TVA (20%) » et « TVA 20 % » : le taux précise le libellé d'un montant.
_TAUX = re.compile(r"\(? ?\d{1,3}(?:[.,]\d{1,2})? ?% ?\)?")
_FIN_DE_TAUX = re.compile(r" ?% ?\)?")
_ESPACE_PERDUE = re.compile(r"\d{4}.*[ \u202f\u00a0]\d|\d[ \u202f\u00a0].*\d{4}")
ESPACE_PERDUE = "Une espace manque dans ce montant, à confirmer"
_ARTICLES = {*"au aux du des de le la les sur par selon".split()}
"""« Le fournisseur » annonce une signature, et « conforme au bon de commande » est une phrase."""


@dataclass(frozen=True)
class Libelle:
    ligne: int
    debut: int
    fin: int
    champ: str
    rang: int
    exact: bool
    haut: tuple[int, int, int] | None = None
    """Ligne, début et fin de la première moitié d'un libellé imprimé sur deux lignes."""

    @property
    def places(self) -> list[tuple[int, int, int]]:
        ici = (self.ligne, self.debut, self.fin)
        return [self.haut, ici] if self.haut else [ici]

    def mots(self, contenu: Sequence[Ligne]) -> list[Mot]:
        return [m for ligne, debut, fin in self.places for m in contenu[ligne].mots(debut, fin)]


@dataclass(frozen=True)
class Reponse:
    """Une valeur possible, pour l'écran qui montre ce que chaque recherche trouve."""

    recherche: int
    page: int
    texte: str
    valeur: str | None
    mots: list[str]
    score: float
    note: float
    raison: str | None
    retenue: bool


class ExtracteurRegles:
    nom = "regles"

    def extraire(self, pages: Sequence[Page], attendu: TypeAttendu) -> list[Champ]:
        trouves, vus = _chercher(pages, attendu)
        return [self._conclure(c, trouves[c.cle], c.cle in vus) for c in attendu.champs]

    def _conclure(self, champ: ChampAttendu, candidats: list[Candidat], vu: bool) -> Champ:
        raison: str | None
        if not candidats:
            if champ.manuscrit:
                raison = A_LIRE
            elif champ.reperes and vu:
                raison = reperes.SANS_REPERE
            elif champ.zone and not vu:
                raison = "Aucune valeur dans la zone de recherche"
            elif champ.recherches:
                raison = SANS_REPONSE
            elif not champ.libelles:
                raison = "Aucun libellé n'est réglé pour ce champ"
            else:
                raison = "Aucune valeur près du libellé" if vu else "Libellé introuvable"
            return Champ(
                cle=champ.cle,
                texte_lu=None,
                valeur=None,
                origine="recuperation",
                modele=self.nom,
                raison=raison,
            )
        retenus, meilleur = _meilleur(candidats, champ)
        score = meilleur.score
        raison = meilleur.raison
        if len({c.valeur for c in retenus if c.valeur is not None}) > 1:
            score, raison = min(score, DOUTE), PLUSIEURS
        return Champ(
            cle=champ.cle,
            texte_lu=meilleur.texte,
            valeur=meilleur.valeur,
            origine="recuperation",
            mots=[m.id for m in meilleur.mots],
            modele=self.nom,
            score=round(score, 4) if meilleur.valeur is not None else 0,
            raison=raison,
        )


def _chercher(
    pages: Sequence[Page], attendu: TypeAttendu, toutes: bool = False
) -> tuple[dict[str, list[Candidat]], set[str]]:
    """Candidats de chaque champ, et champs dont un libellé ou une réponse est imprimé.

    `toutes` : essaie toutes les recherches, même après une réponse sûre.
    """
    lues = [(page, lignes(page)) for page in pages]
    juge = Juge(lues, attendu.champs)
    trouves, vus = _par_libelle(lues, attendu.champs, pages)
    reperes_lus: dict[str, tuple[int, Position]] = {}
    etapes: dict[str, list[list[Candidat]]] = {}
    ordre = reperes.dans_l_ordre(attendu.champs)
    servent = {r.champ for c in attendu.champs for r in c.reperes if r.champ}
    for champ in ordre:
        ici = reperes.resoudre(champ, reperes_lus)
        etapes[champ.cle] = _etapes(lues, ici, pages, trouves[champ.cle], vus, toutes)
        if champ.cle in servent:
            # Sa place sert tout de suite aux champs suivants.
            juge.noter({champ.cle: etapes[champ.cle]})
            retenus = _retenir(etapes[champ.cle], champ, False)
            if _avec_valeur(retenus) and (lu := _meilleur(retenus, champ)[1]).mots:
                reperes_lus[champ.cle] = lu.page, reperes.boite(lu.mots)
    juge.noter({c: e for c, e in etapes.items() if c not in servent})
    return {c.cle: _retenir(etapes[c.cle], c, toutes) for c in attendu.champs}, vus


def _etapes(
    lues: Lues,
    champ: ChampAttendu,
    pages: Sequence[Page],
    par_libelle: list[Candidat],
    vus: set[str],
    toutes: bool,
) -> list[list[Candidat]]:
    """Ce que donnent les libellés et la zone, puis chaque recherche."""
    if champ.zone and not champ.manuscrit and champ.cle not in vus:
        zones = [c for p, x in _pages_utiles(lues, champ, pages) for c in _lire_zone(p, x, champ)]
        # La page où le repère est imprimé passe avant celles où le cadre est lu au hasard.
        guides = [c for c in zones if c.raison != reperes.ANCRE_ABSENTE]
        par_libelle += guides or zones
    if champ.reperes and par_libelle:
        vus.add(champ.cle)
    if champ.sur_image:
        # Le libellé donnerait la première option imprimée, cochée ou non.
        par_libelle = []
    etapes = [_selon_les_reperes(par_libelle, champ, pages)]
    # Un script peut encore écarter une réponse sûre : toutes les recherches sont alors utiles.
    toutes = toutes or bool(champ.script)
    for rang, voulue in enumerate(champ.recherches, 1):
        if champ.manuscrit or (not toutes and _reponse_sure(_retenir(etapes, champ, False), champ)):
            break
        nouveaux = _par_recherche(lues, champ, voulue, pages)
        if nouveaux:
            vus.add(champ.cle)
        if not isinstance(voulue, ParSignature):
            nouveaux = _selon_les_reperes(nouveaux, champ, pages)
        etapes.append([replace(c, recherche=rang) for c in nouveaux])
    return etapes


def _retenir(etapes: Sequence[list[Candidat]], champ: ChampAttendu, toutes: bool) -> list[Candidat]:
    if toutes:
        return [c for etape in etapes for c in etape]
    gardes = etapes[0]
    for nouveaux in etapes[1:]:
        if _reponse_sure(gardes, champ):
            break
        # Une réponse douteuse reste, tant qu'une autre recherche ne fait pas mieux.
        if _reponse_sure(nouveaux, champ) or not _avec_valeur(gardes):
            gardes = nouveaux
    return gardes


def _pages_utiles(
    lues: Lues, champ: ChampAttendu, pages: Sequence[Page]
) -> Iterator[tuple[Page, Sequence[Ligne]]]:
    permises = {p.numero for p in pages_voulues(pages, champ)}
    for page, contenu in lues:
        if page.numero in permises and reperes.page_permise(page, champ):
            yield page, contenu


def _par_libelle(
    lues: Lues, champs: Sequence[ChampAttendu], pages: Sequence[Page]
) -> tuple[dict[str, list[Candidat]], set[str]]:
    demandes = {c.cle: c for c in champs}
    permises = {c.cle: {p.numero for p, _ in _pages_utiles(lues, c, pages)} for c in champs}
    trouves: dict[str, list[Candidat]] = {c.cle: [] for c in champs}
    vus: set[str] = set()
    for page, contenu in lues:
        libelles = list(chercher_libelles(contenu, champs))
        for libelle in libelles:
            champ = demandes[libelle.champ]
            if page.numero not in permises[champ.cle] or _faux_nom(champ, contenu, libelle):
                continue
            if exclue(page, libelle.mots(contenu), champ):
                continue
            vus.add(champ.cle)
            if champ.manuscrit:
                continue
            if champ.ancre:
                update: dict[str, object] = {
                    "zone": reperes.zone_sur(page, champ),
                    "ancre": None,
                    "secours": [],
                }
                champ = champ.model_copy(update=update)
            if candidat := _lire_valeur(page, contenu, libelle, libelles, champ):
                mots = libelle.mots(contenu)
                trouves[champ.cle].append(
                    replace(candidat, libelle=mots, exact=libelle.exact, page=page.numero)
                )
    return trouves, vus


def _par_recherche(
    lues: Lues, champ: ChampAttendu, voulue: Recherche, pages: Sequence[Page]
) -> list[Candidat]:
    if isinstance(voulue, ParLibelle):
        seul = champ.model_copy(update={"libelles": voulue.libelles, "cote": voulue.cote})
        return _par_libelle(lues, [seul], pages)[0][champ.cle]
    if isinstance(voulue, ParCase | ParSignature):
        return images.chercher(_pages_utiles(lues, champ, pages), champ, voulue)
    trouves = []
    for page, contenu in _pages_utiles(lues, champ, pages):
        zone = reperes.zone_sur(page, champ)
        for ligne, debut, fin, langue in _reponses(page, contenu, voulue):
            if not dans_la_zone(ligne.mots(debut, fin), zone):
                continue
            if isinstance(voulue, ParParagraphe) and champ.genre is not GenreChamp.TEXTE:
                place = _reperer(ligne, debut, fin, champ)
            else:
                place = _sans_la_monnaie(ligne, debut, fin, champ)
            if place is None:
                continue
            lu = _candidat(ligne, place, champ, langue or page.langue, _PAR_RECHERCHE, 0)
            if lu.valeur is not None:
                trouves.append(replace(lu, page=page.numero))
    return trouves


def _reponses(
    page: Page, contenu: Sequence[Ligne], voulue: Recherche
) -> Iterator[tuple[Ligne, int, int, str | None]]:
    if isinstance(voulue, ParParagraphe):
        for mots in blocs.chercher(page, voulue):
            ligne = assembler(page.numero, mots, 0.0)
            yield ligne, 0, len(ligne.texte), None
    elif isinstance(voulue, ParCodeBarres):
        for code in page.codes:
            genre = "matrice" if code.matrice else "lineaire"
            sens = "vertical" if code.vertical else "horizontal"
            if voulue.genre not in ("tous", genre) or voulue.sens not in ("tous", sens):
                continue
            if voulue.motif and not respecte(voulue.motif, code.texte):
                continue
            mot = Mot(id=code.id, texte=code.texte, position=code.position, score=None)
            ligne = assembler(page.numero, [mot], 0.0)
            yield ligne, 0, len(ligne.texte), None
    elif isinstance(voulue, ParGroupe):
        for t in groupes.chercher(page, contenu, voulue, _MOTIF_MONTANT):
            yield t.ligne, t.debut, t.fin, t.langue
    else:
        for ligne in contenu:
            for debut, fin, langue in recherche.reperer(ligne, voulue, _MOTIF_MONTANT):
                yield ligne, debut, fin, langue


def _sans_la_monnaie(ligne: Ligne, debut: int, fin: int, champ: ChampAttendu) -> tuple[int, int]:
    """Une expression qui prend aussi « € » donne quand même un montant."""
    if champ.genre is GenreChamp.MONTANT:
        lus = list(re.compile(_MOTIF_MONTANT).finditer(ligne.texte, debut, fin))
        if len(lus) == 1:
            return lus[0].span()
    return debut, fin


def _selon_les_reperes(
    candidats: Iterable[Candidat], champ: ChampAttendu, pages: Sequence[Page]
) -> list[Candidat]:
    par_numero = {p.numero: p for p in pages}
    candidats = [c for c in candidats if not exclue(par_numero[c.page], c.mots, champ)]
    if not champ.reperes:
        return candidats
    gardes = []
    for c in candidats:
        page = par_numero[c.page]
        if note := reperes.noter(page, c.mots, champ):
            raison = c.raison or (None if note >= 1 else LOIN_DU_REPERE)
            attendu = any(r.presence != "interdit" for r in champ.reperes)
            if attendu and not c.libelle and not reperes.un_repere_present(page, champ):
                # Sans libellé ni repère, rien ne situe la valeur.
                raison, note = raison or reperes.REPERE_ABSENT, note * DOUTE
            loin = reperes.eloignement(page, c.mots, champ)
            gardes.append(
                replace(c, note=note, score=c.score * note, raison=raison, eloignement=loin)
            )
    return gardes


def _avec_valeur(candidats: Sequence[Candidat]) -> bool:
    return any(c.valeur is not None for c in candidats)


def _reponse_sure(candidats: Sequence[Candidat], champ: ChampAttendu) -> bool:
    if not _avec_valeur(candidats):
        return False
    retenus, meilleur = _meilleur(candidats, champ)
    valeurs = {c.valeur for c in retenus if c.valeur is not None}
    return meilleur.valeur is not None and meilleur.raison is None and len(valeurs) == 1


def _meilleur(
    candidats: Sequence[Candidat], champ: ChampAttendu
) -> tuple[list[Candidat], Candidat]:
    # « Ciment » ressemble à « Client » : un libellé exact passe avant un libellé mal lu.
    exacts = [c for c in candidats if c.exact and c.valeur is not None]
    candidats = exacts or candidats
    rang = min(c.rang for c in candidats)
    retenus = [c for c in candidats if c.rang == rang]
    if champ.choix != "aucun" and (choisi := _choisir(retenus, champ)):
        return [choisi], choisi
    return retenus, max(retenus, key=lambda c: (c.valeur is not None, c.note, c.score))


def _choisir(candidats: Sequence[Candidat], champ: ChampAttendu) -> Candidat | None:
    """La personne a dit laquelle garder. Les candidats sont dans l'ordre de lecture."""
    lus = [c for c in candidats if c.valeur is not None]
    if not lus:
        return None
    if champ.choix == "plus_grande" and champ.genre is GenreChamp.MONTANT:
        return max(lus, key=lambda c: Decimal(c.valeur or 0))
    if champ.choix == "plus_grande" and champ.genre is GenreChamp.DATE:
        return max(lus, key=lambda c: c.valeur or "")
    if champ.choix == "proche":
        return min(lus, key=lambda c: (-c.note, c.eloignement))
    return lus[-1] if champ.choix == "derniere" else lus[0]


def repondre(pages: Sequence[Page], champ: ChampAttendu) -> list[Reponse]:
    """Tout ce que les libellés et chaque recherche trouvent, avec la réponse retenue."""
    seul = TypeAttendu(code="essai", nom="Essai", champs=[champ])
    retenue = ExtracteurRegles().extraire(pages, seul)[0]
    trouves, _ = _chercher(pages, seul, toutes=True)
    return [
        Reponse(
            c.recherche,
            c.page,
            c.texte,
            c.valeur,
            [m.id for m in c.mots],
            round(c.score, 4),
            round(c.note, 4),
            c.raison,
            c.valeur is not None and [m.id for m in c.mots] == retenue.mots,
        )
        for c in trouves[champ.cle]
    ]


def libelles_utiles(pages: Sequence[Page], attendu: TypeAttendu) -> dict[str, list[str]]:
    """Mots du libellé qui a donné la valeur de chaque champ, pour le montrer sur la page."""
    trouves, _ = _chercher(pages, attendu)
    return {
        champ.cle: [m.id for m in _meilleur(candidats, champ)[1].libelle]
        for champ in attendu.champs
        if (candidats := trouves[champ.cle])
    }


def chercher_libelles(
    contenu: Sequence[Ligne], champs: Sequence[ChampAttendu]
) -> Iterator[Libelle]:
    """Le libellé le plus long gagne : « Date » ne prend pas la place de « Date d'échéance »."""
    possibles = [
        Libelle(numero, debut, fin, champ.cle, rang, exact)
        for numero, ligne in enumerate(contenu)
        for champ in champs
        for rang, libelle in enumerate(champ.libelles)
        for debut, fin, exact in occurrences(ligne.simple, simplifier(libelle), champ.exactitude)
    ]
    possibles += _sur_deux_lignes(contenu, champs, {(x.champ, x.rang) for x in possibles})
    possibles.sort(key=lambda x: (sum(a - b for _, a, b in x.places), not x.exact, x.rang))
    pris: list[Libelle] = []
    occupes: dict[int, list[tuple[int, int]]] = {}
    for possible in possibles:
        libre = all(
            fin <= a or debut >= b
            for ligne, debut, fin in possible.places
            for a, b in occupes.get(ligne, ())
        )
        if libre:
            pris.append(possible)
            for ligne, debut, fin in possible.places:
                occupes.setdefault(ligne, []).append((debut, fin))
    yield from sorted(pris, key=lambda x: (x.ligne, x.debut))


def _sur_deux_lignes(
    contenu: Sequence[Ligne], champs: Sequence[ChampAttendu], vus: Set[tuple[str, int]]
) -> Iterator[Libelle]:
    """« Date de », puis « facturation » juste en dessous, dans la même colonne.

    Seulement pour un libellé qui n'est nulle part en entier sur la page.
    """
    voulus = [
        (champ, rang, mots)
        for champ in champs
        for rang, libelle in enumerate(champ.libelles)
        if champ.exactitude != "exacte"
        and (champ.cle, rang) not in vus
        and len(mots := re.findall(r"[^\W_]+", simplifier(libelle))) > 1
    ]
    if not voulus:
        return
    cases = [_cases(ligne) for ligne in contenu]
    for haut, bas in pairwise(range(len(contenu))):
        for a, b in product(cases[haut], cases[bas]):
            if not _l_une_sous_l_autre(contenu[haut].mots(*a), contenu[bas].mots(*b)):
                continue
            dessus, dessous = (
                [(m.start(), m.end()) for m in _MOT.finditer(contenu[i].simple, *case)]
                for i, case in ((haut, a), (bas, b))
            )
            for champ, rang, mots in voulus:
                n, reste = len(dessus), len(mots) - len(dessus)
                if not 0 < n < len(mots) or reste > len(dessous):
                    continue
                lus = [contenu[haut].simple[x:y] for x, y in dessus]
                lus += [contenu[bas].simple[x:y] for x, y in dessous[:reste]]
                if all(ressemble(x, y, champ.exactitude) for x, y in zip(lus, mots, strict=True)):
                    place = (haut, dessus[0][0], a[1])
                    fin = dessous[reste - 1][1]
                    yield Libelle(bas, dessous[0][0], fin, champ.cle, rang, lus == mots, place)


def _cases(ligne: Ligne) -> list[tuple[int, int]]:
    """Début et fin de chaque colonne de la ligne."""
    cases, debut = [], 0
    for morceau in ligne.texte.split("\t"):
        if morceau.strip():
            cases.append((debut, debut + len(morceau)))
        debut += len(morceau) + 1
    return cases


def _l_une_sous_l_autre(dessus: Sequence[Mot], dessous: Sequence[Mot]) -> bool:
    if not dessus or not dessous:
        return False
    a, b = reperes.boite(dessus), reperes.boite(dessous)
    hauteur = max(a[3] - a[1], b[3] - b[1])
    return b[1] - a[3] <= _INTERLIGNE * hauteur and a[0] < b[2] and b[0] < a[2]


def _lire_valeur(
    page: Page,
    contenu: Sequence[Ligne],
    libelle: Libelle,
    libelles: Sequence[Libelle],
    champ: ChampAttendu,
) -> Candidat | None:
    facteur = 1.0 if libelle.exact else _LIBELLE_MAL_LU
    if champ.cote == "gauche":
        return _a_gauche(page, contenu, libelle, libelles, champ, _AILLEURS * facteur)
    if champ.cote != "dessous" and champ.cote != "dessus":
        trouve = _a_droite(page, contenu, libelle, libelles, champ, _A_DROITE * facteur)
        if trouve is None and libelle.haut:
            # La valeur peut être en face de la première moitié du libellé.
            ligne, debut, fin = libelle.haut
            face = replace(libelle, ligne=ligne, debut=debut, fin=fin, haut=None)
            trouve = _a_droite(page, contenu, face, libelles, champ, _A_DROITE * facteur)
        if trouve or champ.cote == "droite":
            return trouve
    if champ.cote == "dessus" and libelle.haut:
        ligne, debut, fin = libelle.haut
        libelle = replace(libelle, ligne=ligne, debut=debut, fin=fin, haut=None)
    suite = contenu[libelle.ligne].simple[libelle.fin :].split("\t")[0]
    if _autre_date(champ, suite) or _dans_une_phrase(champ, contenu, libelle):
        return None
    voisine = _ligne_voisine(page, contenu, libelle, libelles, champ, champ.cote == "dessus")
    if voisine is None:
        return _eloignee(page, contenu, libelle, libelles, champ, _ELOIGNEE * facteur)
    score = _AILLEURS if champ.cote == "dessus" else _EN_DESSOUS
    if champ.cote != "dessus" and _est_un_titre(champ, contenu, libelle, voisine):
        score = _TITRE
    trouve = _valeur(
        voisine,
        0,
        len(voisine.texte),
        champ,
        page.langue,
        score * facteur,
        libelle.rang,
    )
    return trouve or _eloignee(page, contenu, libelle, libelles, champ, _ELOIGNEE * facteur)


def _eloignee(
    page: Page,
    contenu: Sequence[Ligne],
    libelle: Libelle,
    libelles: Sequence[Libelle],
    champ: ChampAttendu,
    score: float,
) -> Candidat | None:
    """La personne a réglé « en dessous » ou « au-dessus » : la valeur peut être plus loin.

    « Total », « en euros », puis « 90,00 » : les lignes d'un autre genre sont passées.
    """
    porteurs = contenu[libelle.ligne].mots(libelle.debut, libelle.fin)
    if champ.cote not in ("dessous", "dessus") or not porteurs:
        return None
    ici = reperes.boite(porteurs)
    hauteur = max(m.position[3] - m.position[1] for m in porteurs)
    marge = _DECALE * hauteur * (page.hauteur / page.largeur if page.largeur else 1.0)
    blanc = marge / _DECALE
    titres = [
        m.position
        for m in contenu[libelle.ligne].mots(0, len(contenu[libelle.ligne].texte))
        if m.position[0] > ici[2] + blanc or m.position[2] < ici[0] - blanc
    ]
    pris = {m.id for x in libelles for ou, a, b in x.places for m in contenu[ou].mots(a, b)}
    possibles = []
    for ligne in contenu:
        for groupe in _colonnes(ligne):
            la = reperes.boite(groupe)
            ecart = la[1] - ici[3] if champ.cote == "dessous" else ici[1] - la[3]
            decalage = max(la[0] - ici[2], ici[0] - la[2], 0.0)
            if not -hauteur / 2 <= ecart <= _LOIN * hauteur or decalage > marge:
                continue
            # Une valeur décalée, sous le titre d'une autre colonne, est à cette colonne.
            ailleurs = decalage and any(t[0] < la[2] and t[2] > la[0] for t in titres)
            if not ailleurs and not any(m.id in pris for m in groupe):
                possibles.append((ecart, decalage, ligne.page, groupe))
    for _, _, numero, groupe in sorted(possibles, key=lambda x: x[:2]):
        voisine = assembler(numero, groupe, 0.0)
        fin = len(voisine.texte)
        if lu := _valeur(voisine, 0, fin, champ, page.langue, score, libelle.rang):
            return lu
    return None


def _a_droite(
    page: Page,
    contenu: Sequence[Ligne],
    libelle: Libelle,
    libelles: Sequence[Libelle],
    champ: ChampAttendu,
    score: float,
) -> Candidat | None:
    ligne = contenu[libelle.ligne]
    suivants = [
        debut
        for x in libelles
        for numero, debut, _ in x.places
        if numero == libelle.ligne and debut >= libelle.fin
    ]
    fin = min(suivants, default=len(ligne.texte))
    return _valeur(ligne, libelle.fin, fin, champ, page.langue, score, libelle.rang)


def _a_gauche(
    page: Page,
    contenu: Sequence[Ligne],
    libelle: Libelle,
    libelles: Sequence[Libelle],
    champ: ChampAttendu,
    score: float,
) -> Candidat | None:
    """La valeur la plus proche du libellé, dans la colonne qui le précède."""
    ligne = contenu[libelle.ligne]
    precedents = [
        fin
        for x in libelles
        for numero, _, fin in x.places
        if numero == libelle.ligne and fin <= libelle.debut
    ]
    debut = max(precedents, default=0)
    fin = debut + len(ligne.texte[debut : libelle.debut].rstrip(" \t:=.–—-_*"))
    debut = max(debut, ligne.texte.rfind("\t", debut, fin) + 1)
    debut, fin = restreindre(ligne, debut, fin, champ.zone)
    derniere, depuis = None, debut
    while depuis < fin and (place := _reperer(ligne, depuis, fin, champ)):
        derniere, depuis = place, max(place[1], depuis + 1)
    if derniere is None:
        return None
    return _candidat(ligne, derniere, champ, page.langue, score, libelle.rang)


def _lire_zone(page: Page, contenu: Sequence[Ligne], champ: ChampAttendu) -> list[Candidat]:
    """Sans libellé trouvé, la zone seule donne la valeur. Un libellé manquant laisse un doute."""
    zone, doute = reperes.suivre(page, champ)
    assert zone is not None
    if champ.libelles and doute is None:
        doute = SANS_LIBELLE
    if champ.genre is GenreChamp.TEXTE:
        # Une adresse tient souvent sur plusieurs lignes.
        mots = [m for m in page.mots if dedans(m, zone)]
        lues = [assembler(page.numero, mots, 0.0)] if mots else []
        if doute is None and any(_depasse(ligne, zone) for ligne in contenu):
            doute = DEPASSE
    else:
        lues = list(contenu)
    trouves = []
    for ligne in lues:
        debut, fin = _en_entier(
            ligne, *restreindre(ligne, 0, len(ligne.texte), zone), champ, (0, len(ligne.texte))
        )
        while debut < fin and (place := _reperer(ligne, debut, fin, champ)):
            lu = _candidat(ligne, place, champ, page.langue, _DANS_LA_ZONE, 0)
            if doute:
                lu = replace(lu, score=min(lu.score, DOUTE), raison=lu.raison or doute)
            trouves.append(replace(lu, page=page.numero))
            debut = max(place[1], debut + 1)
    return trouves


def _depasse(ligne: Ligne, zone: Position) -> bool:
    """Un nom plus long que sur l'exemple serait coupé sans que personne ne le voie."""
    for groupe in _colonnes(ligne):
        for mot, suivant in pairwise(groupe):
            if dedans(mot, zone) and not dedans(suivant, zone):
                return True
    return False


def _ligne_voisine(
    page: Page,
    contenu: Sequence[Ligne],
    libelle: Libelle,
    libelles: Sequence[Libelle],
    champ: ChampAttendu,
    dessus: bool,
) -> Ligne | None:
    """Mots placés sous le libellé, ou au-dessus, dans la même colonne."""
    porteurs = contenu[libelle.ligne].mots(libelle.debut, libelle.fin)
    if not porteurs:
        return None
    gauche, droite = porteurs[0].position[0], porteurs[-1].position[2]
    haut, bas = min(m.position[1] for m in porteurs), max(m.position[3] for m in porteurs)
    hauteur = max(m.position[3] - m.position[1] for m in porteurs)
    rapport = page.largeur / page.hauteur if page.hauteur else 1.0
    rang = libelle.ligne
    apres = range(rang + 1, min(rang + 1 + _LIGNES_VOISINES, len(contenu)))
    avant = range(rang - 1, max(rang - 1 - _LIGNES_VOISINES, -1), -1)
    for numero in avant if dessus else apres:
        ligne = contenu[numero]
        occupes = {
            m.id
            for x in libelles
            for ou, debut, fin in x.places
            if ou == numero
            for m in ligne.mots(debut, fin)
        }
        groupes = _colonnes(ligne)
        for groupe in groupes:
            debut, fin = groupe[0].position[0], groupe[-1].position[2]
            ecart = haut - groupe[0].position[3] if dessus else groupe[0].position[1] - bas
            proche = ecart <= 2 * hauteur
            chevauche = debut < droite and fin > gauche
            if proche and chevauche and not any(m.id in occupes for m in groupe):
                return assembler(ligne.page, groupe, rapport)
    return None


def _colonnes(ligne: Ligne) -> list[list[Mot]]:
    colonnes, debut = [], 0
    for morceau in ligne.texte.split("\t"):
        if mots := ligne.mots(debut, debut + len(morceau)):
            colonnes.append(mots)
        debut += len(morceau) + 1
    return colonnes


def _valeur(
    ligne: Ligne,
    debut: int,
    fin: int,
    champ: ChampAttendu,
    langue: str | None,
    regle: float,
    rang: int,
) -> Candidat | None:
    depart, taux = debut, False
    if champ.genre is GenreChamp.MONTANT:
        debut, taux = _passer_le_taux(ligne, debut, fin)
    liaison = _LIAISON.match(ligne.texte, debut, fin)
    debut = liaison.end() if liaison else debut
    separe = "\t" in ligne.texte[depart:debut]
    if taux and separe and len(_montants(ligne, debut, fin)) > 1:
        # « TVA (20%)     1000,00     200,00 » : la base ou la taxe, rien ne le dit ici.
        return None
    # Une valeur ne traverse pas une colonne vide.
    colonne = ligne.texte.find("\t", debut, fin)
    fin = colonne if colonne >= 0 else fin
    debut, fin = _en_entier(ligne, *restreindre(ligne, debut, fin, champ.zone), champ, (debut, fin))
    if debut >= fin:
        return None
    place = _reperer(ligne, debut, fin, champ)
    if place is None or _autre_date(champ, ligne.simple[debut : place[0]]):
        return None
    if separe and champ.genre is GenreChamp.NUMERO and place[0] != debut:
        # « Client        Dossier 42 » : le numéro appartient à l'autre colonne.
        return None
    return _candidat(ligne, place, champ, langue, regle, rang)


def _en_entier(
    ligne: Ligne, debut: int, fin: int, champ: ChampAttendu, limites: tuple[int, int]
) -> tuple[int, int]:
    """Un cadre tracé autour de « 250,00 » coupe « 1 250,00 » : le montant entier est repris."""
    if champ.genre is GenreChamp.MONTANT and debut < fin:
        for lu in re.compile(_MOTIF_MONTANT).finditer(ligne.texte, *limites):
            if lu.start() < fin and lu.end() > debut:
                debut, fin = min(debut, lu.start()), max(fin, lu.end())
    return debut, fin


def _passer_le_taux(ligne: Ligne, debut: int, fin: int) -> tuple[int, bool]:
    """Fin du taux placé juste après le libellé, et s'il y en a un."""
    if debut and ligne.texte[debut - 1].isdigit():
        # Le libellé réglé est « TVA (20%) » : il s'arrête à son dernier chiffre.
        taux = _FIN_DE_TAUX.match(ligne.texte, debut, fin)
    else:
        liaison = _LIAISON.match(ligne.texte, debut, fin)
        # Un taux dans une autre colonne n'est plus une précision du libellé.
        colle = liaison is not None and "\t" not in liaison[0]
        taux = _TAUX.match(ligne.texte, liaison.end(), fin) if liaison and colle else None
    return (taux.end(), True) if taux else (debut, False)


def _montants(ligne: Ligne, debut: int, fin: int) -> list[str]:
    motif = re.compile(MOTIFS[GenreChamp.MONTANT])
    return [m[0] for m in motif.finditer(ligne.texte, debut, fin)]


def _faux_nom(champ: ChampAttendu, contenu: Sequence[Ligne], libelle: Libelle) -> bool:
    """« Identifiant client : ab123 » et « Client n° 12 » ne donnent pas le nom du client.

    « La facture a été réglée » non plus, même si le libellé « Facturé à » s'y lit sans accents.
    """
    if champ.genre is not GenreChamp.TEXTE:
        return False
    ligne = contenu[libelle.ligne].simple
    avant = re.findall(r"[^\W_]+", ligne[: libelle.debut].rpartition("\t")[2])[-1:]
    if avant and re.match(r" +[^\W\d_]", contenu[libelle.ligne].texte[libelle.fin :]):
        phrase = contenu[libelle.ligne].texte[libelle.fin :].lstrip()
        if phrase[0].islower():
            return True
    apres = re.match(r"[ .]*([^\W\d_]+)[°º. ]", ligne[libelle.fin :])
    mots = {*avant, *([apres[1]] if apres else [])}
    return bool(mots & _IDENTIFIANTS - _mots_connus(champ))


def _dans_une_phrase(champ: ChampAttendu, contenu: Sequence[Ligne], libelle: Libelle) -> bool:
    """La ligne du dessous n'est pas la valeur d'un libellé pris dans une phrase."""
    if champ.genre not in (GenreChamp.TEXTE, GenreChamp.NUMERO):
        return False
    avant = contenu[libelle.ligne].simple[: libelle.debut].rpartition("\t")[2]
    return bool(_ARTICLES & set(re.findall(r"[^\W_]+", avant)[-1:]))


def _est_un_titre(
    champ: ChampAttendu, contenu: Sequence[Ligne], libelle: Libelle, voisine: Ligne
) -> bool:
    if champ.genre is not GenreChamp.TEXTE:
        # Sous « Montant HT », le titre d'une colonne, il y a le montant d'une seule ligne.
        return False
    ligne = contenu[libelle.ligne]
    avant = ligne.simple[: libelle.debut].rpartition("\t")[2]
    apres = ligne.simple[libelle.fin :].partition("\t")[0]
    if not libelle.exact or avant.strip() or apres.strip(" :"):
        return False
    titre, valeur = ligne.mots(libelle.debut, libelle.fin)[0], voisine.mots(0, len(voisine.texte))
    hauteur = titre.position[3] - titre.position[1]
    return bool(valeur) and abs(valeur[0].position[0] - titre.position[0]) <= hauteur


def est_un_identifiant(champ: ChampAttendu, avant: str) -> bool:
    """Vrai si le texte placé juste avant la valeur annonce un identifiant, pas un nom.

    Dans « Client n° 12 Durand », le numéro est déjà passé : « Durand » reste un nom.
    """
    if champ.genre is not GenreChamp.TEXTE:
        return False
    mots = re.findall(r"[^\W_]+", simplifier(avant))
    chiffres = [i for i, mot in enumerate(mots) if any(c.isdigit() for c in mot)]
    proches = mots[chiffres[-1] + 1 if chiffres else 0 :][-_MOTS_AVANT:]
    return bool(set(proches) & _IDENTIFIANTS - _mots_connus(champ))


def _mots_connus(champ: ChampAttendu) -> set[str]:
    nommes = " ".join((champ.cle, champ.nom, *champ.libelles))
    return set(re.findall(r"[^\W_]+", simplifier(nommes)))


def _autre_date(champ: ChampAttendu, avant: str) -> bool:
    """« Date limite de paiement : 15/03/2027 » n'est pas la date de la facture."""
    if champ.genre is not GenreChamp.DATE:
        return False
    return bool(_AUTRES_DATES & set(re.findall(r"[^\W_]+", avant)) - _mots_connus(champ))


def _candidat(
    ligne: Ligne,
    place: tuple[int, int],
    champ: ChampAttendu,
    langue: str | None,
    regle: float,
    rang: int,
) -> Candidat:
    texte = ligne.texte[place[0] : place[1]]
    mots = ligne.mots(*place)
    score = min([regle, *(m.score for m in mots if m.score is not None)])
    valeur, raison = convertir(champ, texte, langue)
    if champ.genre is GenreChamp.MONTANT and _ESPACE_PERDUE.search(texte):
        raison = raison or ESPACE_PERDUE
    if valeur is None:
        return Candidat(texte, None, mots, 0, rang, raison)
    return Candidat(texte, valeur, mots, min(score, DOUTE) if raison else score, rang, raison)


def est_monnaie(texte: str) -> bool:
    return _MONNAIE.fullmatch(texte) is not None


def isoler(genre: GenreChamp, texte: str) -> str:
    """Retire la monnaie d'un montant, et le « n° » collé à un numéro."""
    if genre is GenreChamp.NUMERO:
        return _PREFIXE.sub("", texte)
    if genre is GenreChamp.MONTANT:
        trouves = re.findall(MOTIFS[genre], _MONNAIE.sub(" ", texte))
        # Deux montants dans la même zone : une personne choisit.
        return trouves[0] if len(trouves) == 1 else texte
    return texte


def _reperer(ligne: Ligne, debut: int, fin: int, champ: ChampAttendu) -> tuple[int, int] | None:
    """Place de la valeur dans la ligne. Les espaces autour n'en font pas partie."""
    if champ.genre is GenreChamp.DATE:
        return dates.reperer(ligne.simple, debut, fin)
    if champ.genre is GenreChamp.LISTE:
        for option in sorted(champ.options, key=len, reverse=True):
            motif = rf"(?<!\w){re.escape(simplifier(option))}(?!\w)"
            if trouve := re.compile(motif).search(ligne.simple, debut, fin):
                return trouve.span()
        return None
    if champ.genre is GenreChamp.OUI_NON:
        lus = list(re.compile(MOTIFS[champ.genre]).finditer(ligne.simple, debut, fin))
        # « Oui  Non » avec des cases à cocher : le texte ne dit pas laquelle est cochée.
        return lus[0].span() if len(lus) == 1 else None
    if champ.forme and champ.genre in (GenreChamp.NUMERO, GenreChamp.TEXTE):
        motif = champ.forme.removeprefix("^").removesuffix("$")
        try:
            forme = regex.search(
                rf"(?<!\w)(?:{motif})(?!\w)", ligne.texte, pos=debut, endpos=fin, timeout=DELAI
            )
        except (TimeoutError, regex.error):
            return None
        if forme:
            debut, fin = forme.span()
            return debut, fin
    if champ.genre is GenreChamp.TEXTE:
        texte = ligne.texte[debut:fin].rstrip(" ;,|")
        if texte.endswith(":"):
            # « Facturé à        Facture N° : » : c'est le libellé d'une autre case.
            return None
        return (debut, debut + len(texte)) if texte else None
    for trouve in re.compile(MOTIFS[champ.genre]).finditer(ligne.texte, debut, fin):
        # Un numéro contient au moins un chiffre : « client » n'en est pas un.
        if any(c.isdigit() for c in trouve[0]) and not (
            # « TVA non applicable, art. 293 B » ne donne pas de montant.
            champ.genre is GenreChamp.MONTANT and _ARTICLE.search(ligne.simple[: trouve.start()])
        ):
            return trouve.span()
    return None
