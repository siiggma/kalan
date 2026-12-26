"""Tableaux réglés par une personne : ses colonnes, ses titres et sa fin.

Deux lectures : une ligne de titres donne la place des colonnes, ou les mêmes éléments reviennent
plusieurs fois sans aucun titre (groupe répété).
"""

import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from itertools import pairwise
from statistics import median

from kalan.extraction import tableau
from kalan.extraction.conversion import convertir
from kalan.extraction.groupes import Trouve, elements
from kalan.extraction.regles import MOTIFS, isoler
from kalan.extraction.tableau import Cellules, Rangee, Zone
from kalan.extraction.zone import pages_voulues
from kalan.modeles import Cellule, Colonne, Mot, Page, Tableau
from kalan.texte import Ligne, contient, occurrences, simplifier
from kalan.types import ChampAttendu, ColonneAttendue, TableauAttendu
from kalan.valeurs import GenreChamp

_CHIFFRES = (GenreChamp.MONTANT, GenreChamp.NUMERO)
_FIN = re.compile(r"^\W*(?:sous[ -]?total|total|totaux|net a payer|a payer|subtotal|amount due)\b")
_REPORT = re.compile(
    r"^\W*(?:a reporter|reports?\b|total a reporter|(?:sous[ -]?total|total) (?:de (?:la )?)?page\b"
    r"|carried forward|brought forward)"
)
"""Ce texte termine la page, pas le tableau."""
_PIED = re.compile(
    r"^\W*(?:(?:modes?|moyens?|conditions?|modalites?) (?:de |du )?(?:paiement|reglement)\b"
    r"|(?:conditions?|reglement|paiement) ?:|iban\b|arretee? (?:la|le) present)"
)
"""Imprimé sous le tableau, parfois au bas de chaque page : lui non plus ne le termine pas."""
_DECALAGE = 0.02
"""En part de la largeur. Les nombres d'une colonne gardent leur bord d'une page à l'autre."""
_SEUIL = 0.9
_ESPACE = 2.0
"""En largeurs de signe."""
INCERTAINE = "Lecture peu sûre"
ABSENTE = "Valeur absente"
SUITE = "Suite du tableau sans ses titres, à confirmer"


def chercher(pages: Sequence[Page], voulus: Sequence[TableauAttendu]) -> list[Tableau]:
    """Un tableau par réglage trouvé, même s'il continue sur plusieurs pages."""
    return [t for voulu in voulus if (t := _un(pages, voulu)) is not None]


def _un(pages: Sequence[Page], voulu: TableauAttendu) -> Tableau | None:
    pages = pages_voulues(pages, voulu)
    parties = _par_titres(pages, voulu) if voulu.lecture == "titres" else _par_groupes(pages, voulu)
    if not parties:
        return None
    return Tableau(
        cle=voulu.cle,
        page=parties[0][0].numero,
        colonnes=[Colonne(titre=c.nom, cle=c.cle) for c in voulu.colonnes],
        lignes=[
            [_convertir(c, ligne.get(c.cle, []), page, doute) for c in voulu.colonnes]
            for page, lignes, doute in parties
            for ligne in lignes
        ],
    )


_Mots = dict[str, list[Mot]]
_Partie = tuple[Page, list[_Mots], str | None]
"""Lignes lues sur une page, et doute qui les concerne toutes."""


def _fini(ligne: Ligne, voulu: TableauAttendu) -> bool:
    """Vrai si les lignes du tableau s'arrêtent ici, au moins sur cette page."""
    return (
        _termine(ligne, voulu)
        or _reporte(ligne)
        or tableau.pied_de_page(ligne)
        or _PIED.match(ligne.simple) is not None
    )


def _reporte(ligne: Ligne) -> bool:
    return _REPORT.match(ligne.simple) is not None or tableau.porte_un_report(ligne)


def _termine(ligne: Ligne, voulu: TableauAttendu) -> bool:
    """Vrai si le tableau est fini pour tout le document."""
    if _reporte(ligne):
        return False
    return (
        _FIN.match(ligne.simple) is not None
        or tableau.porte_un_total(ligne)
        or any(contient(ligne.simple, simplifier(texte)) for texte in voulu.fin)
    )


def _par_titres(pages: Sequence[Page], voulu: TableauAttendu) -> list[_Partie]:
    parties = list[_Partie]()
    ouvert: _Ouvert | None = None
    """Tableau de la page d'avant, tant que sa fin n'est pas imprimée."""
    for page in pages:
        lues, trouvees, rang = tableau.redresser(page), list[_Mots](), 0
        entetes = {i: zones for i, x in enumerate(lues) if (zones := _colonnes(x, voulu))}
        doute = None
        if ouvert and not entetes:
            rangees, rang, sure = _suite(page, lues, ouvert, voulu)
            if rangees:
                doute = None if sure and _memes_bords(ouvert, rangees) else SUITE
                trouvees = [_ranger(r, ouvert.zones) for r in rangees]
                ouvert = _reste_ouvert(lues, rang, ouvert.zones, rangees, voulu)
            else:
                ouvert = None
        while rang < len(lues) and entetes:
            zones = entetes.get(rang)
            if zones is None:
                rang += 1
                continue
            # « Report 30,00 » sous les titres répète le bas de la page d'avant.
            while rang + 1 < len(lues) and _reporte(lues[rang + 1]):
                rang += 1
            rangees, rang = _suivre(page, lues, rang, zones, voulu)
            trouvees += [_ranger(r, zones) for r in rangees]
            ouvert = _reste_ouvert(lues, rang, zones, rangees, voulu)
        if trouvees:
            parties.append((page, trouvees, doute))
    return parties


@dataclass(frozen=True)
class _Ouvert:
    zones: Sequence[Zone]
    rangees: Sequence[Rangee]


def _reste_ouvert(
    lues: Sequence[Ligne],
    rang: int,
    zones: Sequence[Zone],
    rangees: Sequence[Rangee],
    voulu: TableauAttendu,
) -> _Ouvert | None:
    """Vide si une fin est imprimée, juste après les lignes ou plus bas dans la page."""
    if not rangees or any(_termine(x, voulu) for x in lues[rang:]):
        return None
    return _Ouvert(zones, rangees)


def _suivre(
    page: Page,
    lues: Sequence[Ligne],
    titres: int,
    zones: Sequence[Zone],
    voulu: TableauAttendu,
) -> tuple[list[Rangee], int]:
    cadre = tableau.bas_du_cadre(page, lues[titres], zones)
    ouvre = _ouvreur(zones, voulu)
    return tableau.lire(lues, titres, zones, ouvre, lambda x: _fini(x, voulu), cadre)


def _suite(
    page: Page, lues: Sequence[Ligne], ouvert: _Ouvert, voulu: TableauAttendu
) -> tuple[list[Rangee], int, bool]:
    """Lignes d'une page sans titres. Ce qui précède la première, comme un en-tête, est passé.

    Le dernier résultat est faux si des colonnes manquent : la page peut porter autre chose.
    """
    zones, ouvre = ouvert.zones, _ouvreur(ouvert.zones, voulu)
    modele = _remplies(ouvert.rangees, zones)
    proche: int | None = None
    for rang, ligne in enumerate(lues):
        if _termine(ligne, voulu):
            break
        if _fini(ligne, voulu):
            continue
        cellules = tableau.ranger(ligne.mots(0, len(ligne.texte)), zones)
        # Un numéro de page ou une date en haut n'est pas une ligne : il faut autant de colonnes.
        nettes = {i for i, ms in cellules.items() if _lisible(zones[i], ms, voulu)}
        if not ouvre(cellules, None):
            continue
        if modele <= nettes:
            return *_reprendre(page, lues, rang, zones, voulu), True
        # « Facture F-12 du 13/05/2026 (suite) » a des chiffres, mais pas de montant lisible.
        lisible = len(nettes) == len(cellules)
        if proche is None and lisible and tableau.nombres(cellules, zones) >= 2:
            proche = rang if 2 * len(modele & nettes) >= len(modele) else None
    return (
        (*_reprendre(page, lues, proche, zones, voulu), False)
        if proche is not None
        else ([], 0, False)
    )


def _reprendre(
    page: Page,
    lues: Sequence[Ligne],
    rang: int,
    zones: Sequence[Zone],
    voulu: TableauAttendu,
) -> tuple[list[Rangee], int]:
    mots = lues[rang].mots(0, len(lues[rang].texte))
    ouvre = _ouvreur(zones, voulu)
    cadre = tableau.bas_du_cadre(page, lues[rang], zones)
    return tableau.suivre(lues, rang, mots, zones, ouvre, lambda x: _fini(x, voulu), cadre)


def _remplies(rangees: Sequence[Rangee], zones: Sequence[Zone]) -> set[int]:
    """Colonnes réglées qui sont remplies sur toutes les lignes déjà lues."""
    return {i for i, z in enumerate(zones) if z.cle and all(r.cellules.get(i) for r in rangees)}


def _lisible(zone: Zone, mots: Sequence[Mot], voulu: TableauAttendu) -> bool:
    colonne = voulu.colonne(zone.cle or "")
    if colonne is None or colonne.genre not in (GenreChamp.MONTANT, GenreChamp.DATE):
        return True
    champ = ChampAttendu(cle=colonne.cle, nom=colonne.nom, genre=colonne.genre)
    texte = isoler(colonne.genre, " ".join(m.texte for m in mots))
    return convertir(champ, texte, None)[0] is not None


def _memes_bords(ouvert: _Ouvert, rangees: Sequence[Rangee]) -> bool:
    """Les colonnes de nombres sont à la même place : c'est bien le même tableau."""
    for i, zone in enumerate(ouvert.zones):
        if zone.role != "quantite":
            continue
        avant, ici = (
            [ms for r in lues if (ms := r.cellules.get(i))] for lues in (ouvert.rangees, rangees)
        )
        if avant and ici and min(_ecart(avant, ici, cote) for cote in (0, 2)) > _DECALAGE:
            return False
    return True


def _ecart(avant: Sequence[Sequence[Mot]], ici: Sequence[Sequence[Mot]], cote: int) -> float:
    bord = min if cote == 0 else max
    a, b = (median(bord(m.position[cote] for m in ms) for ms in x) for x in (avant, ici))
    return abs(a - b)


def _ouvreur(
    zones: Sequence[Zone], voulu: TableauAttendu
) -> Callable[[Cellules, Cellules | None], bool]:
    """Dit si des cellules commencent une ligne du tableau."""
    exceptions = [simplifier(x) for x in voulu.exceptions]
    maitresse = next((i for i, z in enumerate(zones) if z.cle and z.cle == voulu.maitresse), None)
    # Un tableau de noms seuls n'a aucun chiffre : chaque ligne imprimée est alors une ligne.
    minimum = min(2, sum(c.genre in _CHIFFRES for c in voulu.colonnes))

    def exclue(mots: Sequence[Mot]) -> bool:
        texte = simplifier(" ".join(m.texte for m in mots)).strip(" .:;()")
        return any(texte == x or re.match(rf"{re.escape(x)}(?!\w)", texte) for x in exceptions)

    def ouvre(cellules: Cellules, avant: Cellules | None) -> bool:
        premiers = cellules[min(cellules)]
        if exclue(premiers):
            return False
        if maitresse is not None:
            mots = cellules.get(maitresse, ())
            chiffre = zones[maitresse].role != "quantite" or tableau.nombres(
                {maitresse: mots}, zones
            )
            return bool(mots) and bool(chiffre) and not exclue(mots)
        nombres = tableau.nombres(cellules, zones)
        if nombres >= minimum:
            return True
        # « Transport 50,00 » : un libellé et un seul nombre, dans une colonne déjà remplie.
        autres = [i for i in cellules if zones[i].role != "quantite"]
        pleines = [i for i in cellules if tableau.nombres({i: cellules[i]}, zones)]
        libre = avant is not None and not all(i in avant for i in pleines)
        return nombres == 1 and bool(autres) and not libre

    return ouvre


def _ranger(rangee: Rangee, zones: Sequence[Zone]) -> _Mots:
    return {z.cle: ms for i, z in enumerate(zones) if z.cle and (ms := rangee.cellules.get(i))}


def _colonnes(ligne: Ligne, voulu: TableauAttendu) -> list[Zone] | None:
    """Les colonnes, si cette ligne porte assez de titres. Un titre inconnu garde sa place."""
    pris: list[tuple[int, int, ColonneAttendue]] = []
    possibles = [
        (debut, fin, exact, c)
        for c in voulu.colonnes
        for titre in c.titres or [c.nom]
        for debut, fin, exact in occurrences(ligne.simple, simplifier(titre))
    ]
    possibles.sort(key=lambda x: (not x[2], x[0] - x[1], x[0]))
    for debut, fin, _, colonne in possibles:
        libre = all(fin <= a or debut >= b for a, b, _ in pris)
        if libre and all(colonne is not c for _, _, c in pris):
            pris.append((debut, fin, colonne))
    trouvees = {c.cle for _, _, c in pris}
    exigees = {c.cle for c in voulu.colonnes if c.obligatoire}
    if not exigees <= trouvees or len(pris) < max(min(2, len(voulu.colonnes)), _moitie(voulu)):
        return None
    zones = [_zone(ligne, debut, fin, c) for debut, fin, c in pris]
    connus = {m.id for debut, fin, _ in pris for m in ligne.mots(debut, fin)}
    for groupe in tableau.groupes(ligne):
        for titre in _separer(groupe):
            gauche, droite = titre[0].position[0], titre[-1].position[2]
            if not connus & {m.id for m in titre}:
                zones.append(Zone("", " ".join(m.texte for m in titre), gauche, droite))
                continue
            # « Montant » réglé, « Montant HT » imprimé : la colonne a la largeur des deux mots.
            dedans = [z for z in zones if gauche <= z.gauche and z.droite <= droite]
            if len(dedans) == 1:
                dedans[0].gauche, dedans[0].droite = gauche, droite
    return sorted(zones, key=lambda z: z.gauche)


def _separer(mots: Sequence[Mot]) -> list[list[Mot]]:
    """Titres imprimés près les uns des autres, coupés aux blancs plus larges qu'une espace."""
    signe = sum(m.position[2] - m.position[0] for m in mots) / sum(len(m.texte) for m in mots)
    titres = [[mots[0]]]
    for avant, mot in pairwise(mots):
        if mot.position[0] - avant.position[2] > _ESPACE * signe:
            titres.append([])
        titres[-1].append(mot)
    return titres


def _moitie(voulu: TableauAttendu) -> int:
    return (len(voulu.colonnes) + 1) // 2


def _zone(ligne: Ligne, debut: int, fin: int, colonne: ColonneAttendue) -> Zone:
    mots = ligne.mots(debut, fin)
    role = "quantite" if colonne.genre in _CHIFFRES else "designation"
    if colonne.genre is GenreChamp.DATE:
        role = ""
    titre = ligne.texte[debut:fin]
    return Zone(role, titre, mots[0].position[0], mots[-1].position[2], colonne.cle)


def _par_groupes(pages: Sequence[Page], voulu: TableauAttendu) -> list[_Partie]:
    return [(page, lues, None) for page in pages if (lues := _par_groupe(page, voulu))]


def _par_groupe(page: Page, voulu: TableauAttendu) -> list[_Mots]:
    contenu = tableau.redresser(page)
    fin = next((i for i, x in enumerate(contenu) if _fini(x, voulu)), len(contenu))
    contenu = contenu[:fin]
    premier, *autres = voulu.colonnes
    assert premier.recherche is not None
    debuts = _un_par_ligne(elements(contenu, premier.recherche, MOTIFS[GenreChamp.MONTANT]))
    trouves = {
        c.cle: elements(contenu, c.recherche, MOTIFS[GenreChamp.MONTANT])
        for c in autres
        if c.recherche
    }
    rangs = {id(ligne): i for i, ligne in enumerate(contenu)}
    lignes = []
    for i, debut in enumerate(debuts):
        ici = rangs[id(debut.ligne)]
        suite = rangs[id(debuts[i + 1].ligne)] if i + 1 < len(debuts) else len(contenu)
        pris = {m.id for m in debut.mots}
        ligne: _Mots = {premier.cle: debut.mots}
        for cle, possibles in trouves.items():
            for t in possibles:
                dedans = ici <= rangs[id(t.ligne)] < max(suite, ici + 1)
                if dedans and not pris & {m.id for m in t.mots}:
                    ligne[cle] = t.mots
                    pris |= {m.id for m in t.mots}
                    break
        if all(c.cle in ligne for c in autres if c.obligatoire):
            lignes.append(ligne)
    return lignes


def _un_par_ligne(trouves: Sequence[Trouve]) -> list[Trouve]:
    gardes: list[Trouve] = []
    for t in trouves:
        if not gardes or gardes[-1].ligne is not t.ligne:
            gardes.append(t)
    return gardes


def _convertir(
    colonne: ColonneAttendue, mots: Sequence[Mot], page: Page, doute: str | None
) -> Cellule:
    lue = tableau.cellule(mots)
    if not mots:
        return lue.model_copy(update={"raison": ABSENTE if colonne.obligatoire else None})
    champ = ChampAttendu(cle=colonne.cle, nom=colonne.nom, genre=colonne.genre)
    valeur, raison = convertir(champ, isoler(colonne.genre, lue.texte), page.langue)
    if valeur is not None and raison is None and (lue.score or 1) < _SEUIL:
        raison = INCERTAINE
    raison = raison or doute
    return lue.model_copy(update={"valeur": valeur, "raison": raison, "page": page.numero})
