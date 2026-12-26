"""Tableaux réglés par une personne : ses colonnes, ses titres et sa fin.

Deux lectures : une ligne de titres donne la place des colonnes, ou les mêmes éléments reviennent
plusieurs fois sans aucun titre (groupe répété).
"""

import re
from collections.abc import Sequence
from itertools import pairwise

from kalan.extraction import tableau
from kalan.extraction.conversion import convertir
from kalan.extraction.groupes import Trouve, elements
from kalan.extraction.regles import MOTIFS, isoler
from kalan.extraction.tableau import Rangee, Zone
from kalan.modeles import Cellule, Colonne, Mot, Page, Tableau
from kalan.texte import Ligne, contient, occurrences, simplifier
from kalan.types import ChampAttendu, ColonneAttendue, TableauAttendu
from kalan.valeurs import GenreChamp

_CHIFFRES = (GenreChamp.MONTANT, GenreChamp.NUMERO)
_FIN = re.compile(r"^\W*(?:sous[ -]?total|total|totaux|net a payer|a payer|subtotal|amount due)\b")
_SEUIL = 0.9
_ESPACE = 2.0
"""En largeurs de signe."""
INCERTAINE = "Lecture peu sûre"
ABSENTE = "Valeur absente"


def chercher(pages: Sequence[Page], voulus: Sequence[TableauAttendu]) -> list[Tableau]:
    """Un tableau par réglage trouvé, même s'il continue sur plusieurs pages."""
    return [t for voulu in voulus if (t := _un(pages, voulu)) is not None]


def _un(pages: Sequence[Page], voulu: TableauAttendu) -> Tableau | None:
    if voulu.page != "toutes":
        pages = pages[:1] if voulu.page == "premiere" else pages[-1:]
    lire = _par_titres if voulu.lecture == "titres" else _par_groupe
    parties = [(page, lues) for page in pages if (lues := lire(page, voulu))]
    if not parties:
        return None
    return Tableau(
        cle=voulu.cle,
        page=parties[0][0].numero,
        colonnes=[Colonne(titre=c.nom, cle=c.cle) for c in voulu.colonnes],
        lignes=[
            [_convertir(c, ligne.get(c.cle, []), page) for c in voulu.colonnes]
            for page, lignes in parties
            for ligne in lignes
        ],
    )


_Mots = dict[str, list[Mot]]


def _fini(ligne: Ligne, voulu: TableauAttendu) -> bool:
    return _FIN.match(ligne.simple) is not None or any(
        contient(ligne.simple, simplifier(texte)) for texte in voulu.fin
    )


def _par_titres(page: Page, voulu: TableauAttendu) -> list[_Mots]:
    lues, trouvees, rang = tableau.redresser(page), list[_Mots](), 0
    # Un tableau de noms seuls n'a aucun chiffre : chaque ligne imprimée est alors une ligne.
    chiffres = sum(c.genre in _CHIFFRES for c in voulu.colonnes)
    while rang < len(lues):
        zones = _colonnes(lues[rang], voulu)
        if zones is None:
            rang += 1
            continue
        rangees, rang = tableau.lire(
            lues, rang, zones, min(2, chiffres), lambda ligne: _fini(ligne, voulu)
        )
        trouvees += [_ranger(r, zones) for r in rangees]
    return trouvees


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


def _convertir(colonne: ColonneAttendue, mots: Sequence[Mot], page: Page) -> Cellule:
    lue = tableau.cellule(mots)
    if not mots:
        return lue.model_copy(update={"raison": ABSENTE if colonne.obligatoire else None})
    champ = ChampAttendu(cle=colonne.cle, nom=colonne.nom, genre=colonne.genre)
    valeur, raison = convertir(champ, isoler(colonne.genre, lue.texte), page.langue)
    if valeur is not None and raison is None and (lue.score or 1) < _SEUIL:
        raison = INCERTAINE
    return lue.model_copy(update={"valeur": valeur, "raison": raison, "page": page.numero})
