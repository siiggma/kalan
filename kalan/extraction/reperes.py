"""Repères réglés par une personne : où une valeur peut être, et de combien la zone se déplace.

Une place n'est pas simplement bonne ou mauvaise : sa note vaut 1 dans la tolérance, puis baisse
jusqu'à 0 au double de la tolérance (logique floue).
"""

import math
from collections.abc import Mapping, Sequence
from typing import Literal

from kalan.modeles import Mot, Page, Position
from kalan.texte import lignes, occurrences, simplifier
from kalan.types import Ancre, ChampAttendu, Exactitude, Repere

SANS_REPERE = "Aucune valeur à la bonne place par rapport au repère"
REPERE_ABSENT = "Aucun repère de ce champ n'est imprimé sur la page, à confirmer"
ANCRE_ABSENTE = "Repère de la zone introuvable : zone lue à sa place d'origine, à confirmer"
ANCRE_DE_SECOURS = "Repère habituel de la zone introuvable : un autre a servi, à confirmer"
_MM = 25.4 / 72
_ACCORD_SECOURS = 3.0
"""En millimètres. Deux repères de secours d'accord valent le repère habituel."""
_LIGNE = 0.6
"""En hauteurs de mot. En dessous, deux textes sont sur la même ligne."""
_COLLE = 0.005
Cote4 = Literal["droite", "dessous", "gauche", "dessus"]


def boite(mots: Sequence[Mot]) -> Position:
    return (
        min(m.position[0] for m in mots),
        min(m.position[1] for m in mots),
        max(m.position[2] for m in mots),
        max(m.position[3] for m in mots),
    )


def trouver(page: Page, texte: str, exactitude: Exactitude = "normale") -> list[list[Mot]]:
    """Mots de ce texte, partout où il est imprimé. Un texte exact passe avant un texte mal lu."""
    # Un même repère est demandé pour chaque réponse possible de chaque champ.
    return page.garder((texte, exactitude), lambda: _trouver(page, texte, exactitude))


def _trouver(page: Page, texte: str, exactitude: Exactitude) -> list[list[Mot]]:
    voulu = simplifier(texte)
    lus = [
        (exact, ligne.mots(debut, fin))
        for ligne in lignes(page)
        for debut, fin, exact in occurrences(ligne.simple, voulu, exactitude)
    ]
    return [m for exact, m in lus if exact] or [m for _, m in lus]


def places(page: Page, repere: Repere, exactitude: Exactitude = "normale") -> list[Position]:
    """Où ce repère est sur la page. Vide s'il n'y est pas."""
    match repere.sorte:
        case "texte":
            return [boite(m) for m in trouver(page, repere.texte, exactitude)]
        case "champ":
            ici = repere._place
            return [ici[1]] if ici and ici[0] == page.numero else []
        case "trait":
            return [
                t.position
                for t in page.traits
                if t.sens == repere.sens and _longueur(page, t.position) >= repere.taille
            ]
        case "blanc":
            return [_bord(b, repere.cote) for b in blancs(page, repere.sens, repere.taille)]
        case "code_barres":
            return [c.position for c in page.codes]


def _longueur(page: Page, p: Position) -> float:
    return max((p[2] - p[0]) * page.largeur, (p[3] - p[1]) * page.hauteur) * _MM


def _bord(blanc: Position, cote: Cote4) -> Position:
    """Le bord de l'espace blanc qui regarde la valeur : c'est de lui que part la distance."""
    gauche, haut, droite, bas = blanc
    return {
        "dessous": (gauche, bas, droite, bas),
        "dessus": (gauche, haut, droite, haut),
        "droite": (droite, haut, droite, bas),
        "gauche": (gauche, haut, gauche, bas),
    }[cote]


def blancs(page: Page, sens: Literal["horizontal", "vertical"], taille: float) -> list[Position]:
    """Bandes sans aucun texte, d'un bord à l'autre du texte. Les marges n'en sont pas."""
    if not page.mots:
        return []
    axe = 1 if sens == "horizontal" else 0
    cote = page.hauteur if axe else page.largeur
    tout = boite(page.mots)
    trouves, fin = list[Position](), tout[axe]
    for debut, bas in sorted((m.position[axe], m.position[axe + 2]) for m in page.mots):
        if (debut - fin) * cote * _MM >= taille:
            trouves.append(
                (tout[0], fin, tout[2], debut) if axe else (fin, tout[1], debut, tout[3])
            )
        fin = max(fin, bas)
    return trouves


def resoudre(champ: ChampAttendu, lus: Mapping[str, tuple[int, Position]]) -> ChampAttendu:
    """Donne leur place aux repères qui sont d'autres champs du document."""
    if not any(r.sorte == "champ" for r in champ.reperes):
        return champ
    resolus = []
    for repere in champ.reperes:
        if repere.sorte == "champ":
            repere = repere.model_copy()
            # Une place déjà donnée vient d'une personne qui a montré ce champ.
            repere._place = lus.get(repere.champ or "") or repere._place
        resolus.append(repere)
    return champ.model_copy(update={"reperes": resolus})


def dans_l_ordre(champs: Sequence[ChampAttendu]) -> list[ChampAttendu]:
    """Un champ qui sert de repère est lu avant ceux qui en dépendent."""
    restants, faits = list(champs), list[ChampAttendu]()
    cles = {c.cle for c in champs}
    while restants:
        connus = {c.cle for c in faits}
        prets = [
            c
            for c in restants
            if all(r.champ in connus or r.champ not in cles for r in c.reperes if r.champ)
        ]
        # Deux champs qui se servent de repère l'un à l'autre : aucun ne passe avant.
        faits += prets or restants
        restants = [c for c in restants if c not in prets] if prets else []
    return faits


def page_permise(page: Page, champ: ChampAttendu) -> bool:
    return all(
        bool(places(page, r, champ.exactitude)) is (r.presence == "obligatoire")
        for r in champ.reperes
        if r.presence != "facultatif"
    )


def un_repere_present(page: Page, champ: ChampAttendu) -> bool:
    return any(
        r.presence != "interdit" and places(page, r, champ.exactitude) for r in champ.reperes
    )


def noter(page: Page, mots: Sequence[Mot], champ: ChampAttendu) -> float:
    """De 0 à 1. Toutes les indications comptent : la moins bonne donne la note."""
    if not page_permise(page, champ):
        return 0.0
    notes = [1.0]
    for repere in champ.reperes:
        if repere.presence != "interdit" and (ici := places(page, repere, champ.exactitude)):
            notes.append(max(_accord(page, p, boite(mots), repere) for p in ici))
    return min(notes)


def eloignement(page: Page, mots: Sequence[Mot], champ: ChampAttendu) -> float:
    """En millimètres, jusqu'au repère le plus proche."""
    x, y = _milieu(boite(mots))
    return min(
        (
            math.hypot((x - a) * page.largeur, (y - b) * page.hauteur) * _MM
            for r in champ.reperes
            if r.presence != "interdit"
            for p in places(page, r, champ.exactitude)
            for a, b in [_milieu(p)]
        ),
        default=math.inf,
    )


def _milieu(p: Position) -> tuple[float, float]:
    return (p[0] + p[2]) / 2, (p[1] + p[3]) / 2


def ecart(page: Page, repere: Sequence[Mot], valeur: Sequence[Mot], cote: Cote4) -> float | None:
    """Distance en millimètres vers ce côté. Vide si la valeur n'y est pas."""
    return _mesurer(page, boite(repere), boite(valeur), cote)


def _mesurer(page: Page, ici: Position, valeur: Position, cote: Cote4) -> float | None:
    """À droite et à gauche : sur la même ligne, d'un bord à l'autre.

    Dessous et dessus : sur une autre ligne, d'un milieu à l'autre.
    """
    dy = _milieu(valeur)[1] - _milieu(ici)[1]
    haute, basse = ici[3] - ici[1], valeur[3] - valeur[1]
    # Un trait ou un bord n'a pas de hauteur : la valeur qui le touche est déjà de l'autre côté.
    ligne = _LIGNE * max(haute, basse) if haute > basse / 4 else basse / 4
    if cote in ("droite", "gauche"):
        distance = valeur[0] - ici[2] if cote == "droite" else ici[0] - valeur[2]
        # Deux mots collés se touchent parfois d'un signe.
        meme = abs(dy) <= ligne and distance > -_COLLE
        return max(0.0, distance) * page.largeur * _MM if meme else None
    distance = dy if cote == "dessous" else -dy
    return distance * page.hauteur * _MM if distance > ligne else None


def _accord(page: Page, ici: Position, valeur: Position, repere: Repere) -> float:
    distance = _mesurer(page, ici, valeur, repere.cote)
    if distance is None:
        return 0.0
    if repere.distance is None:
        return 1.0
    return max(0.0, min(1.0, 2 - abs(distance - repere.distance) / repere.tolerance))


def deplacer(zone: Position, ancre: Ancre, page: Page) -> Position | None:
    """La zone, décalée comme son repère. Vide si le repère n'est pas sur cette page."""
    ici = [boite(m) for m in trouver(page, ancre.texte)]
    if not ici:
        return None
    x, y = ancre.position[0], _milieu(ancre.position)[1]
    proche = min(ici, key=lambda p: math.hypot(p[0] - x, _milieu(p)[1] - y))
    dx, dy = proche[0] - x, _milieu(proche)[1] - y
    gauche, droite = (min(1.0, max(0.0, v + dx)) for v in (zone[0], zone[2]))
    haut, bas = (min(1.0, max(0.0, v + dy)) for v in (zone[1], zone[3]))
    return gauche, haut, droite, bas


def zone_sur(page: Page, champ: ChampAttendu) -> Position | None:
    return suivre(page, champ)[0]


def suivre(page: Page, champ: ChampAttendu) -> tuple[Position | None, str | None]:
    """La zone à sa place sur cette page, et le doute qu'elle laisse."""
    if champ.zone is None or champ.ancre is None:
        return champ.zone, None
    if ici := deplacer(champ.zone, champ.ancre, page):
        return ici, None
    places = [p for a in champ.secours if (p := deplacer(champ.zone, a, page))]
    if not places:
        return champ.zone, ANCRE_ABSENTE
    for rang, place in enumerate(places):
        if any(_ecart_de_place(page, place, autre) <= _ACCORD_SECOURS for autre in places[:rang]):
            return place, None
    return places[0], ANCRE_DE_SECOURS


def _ecart_de_place(page: Page, a: Position, b: Position) -> float:
    (xa, ya), (xb, yb) = _milieu(a), _milieu(b)
    return math.hypot((xa - xb) * page.largeur, (ya - yb) * page.hauteur) * _MM
