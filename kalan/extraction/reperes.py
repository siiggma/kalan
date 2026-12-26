"""Repères réglés par une personne : où une valeur peut être, et de combien la zone se déplace.

Une place n'est pas simplement bonne ou mauvaise : sa note vaut 1 dans la tolérance, puis baisse
jusqu'à 0 au double de la tolérance (logique floue).
"""

import math
from collections.abc import Sequence
from typing import Literal

from kalan.modeles import Mot, Page, Position
from kalan.texte import lignes, occurrences, simplifier
from kalan.types import Ancre, ChampAttendu, Exactitude, Repere

SANS_REPERE = "Aucune valeur à la bonne place par rapport au repère"
REPERE_ABSENT = "Aucun repère de ce champ n'est imprimé sur la page, à confirmer"
ANCRE_ABSENTE = "Repère de la zone introuvable : zone lue à sa place d'origine, à confirmer"
_MM = 25.4 / 72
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
    voulu = simplifier(texte)
    lus = [
        (exact, ligne.mots(debut, fin))
        for ligne in lignes(page)
        for debut, fin, exact in occurrences(ligne.simple, voulu, exactitude)
    ]
    return [m for exact, m in lus if exact] or [m for _, m in lus]


def page_permise(page: Page, champ: ChampAttendu) -> bool:
    return all(
        bool(trouver(page, r.texte, champ.exactitude)) is (r.presence == "obligatoire")
        for r in champ.reperes
        if r.presence != "facultatif"
    )


def un_repere_present(page: Page, champ: ChampAttendu) -> bool:
    return any(
        r.presence != "interdit" and trouver(page, r.texte, champ.exactitude) for r in champ.reperes
    )


def noter(page: Page, mots: Sequence[Mot], champ: ChampAttendu) -> float:
    """De 0 à 1. Toutes les indications comptent : la moins bonne donne la note."""
    if not page_permise(page, champ):
        return 0.0
    notes = [1.0]
    for repere in champ.reperes:
        if repere.presence != "interdit" and (ici := trouver(page, repere.texte, champ.exactitude)):
            notes.append(max(_accord(page, boite(m), boite(mots), repere) for m in ici))
    return min(notes)


def eloignement(page: Page, mots: Sequence[Mot], champ: ChampAttendu) -> float:
    """En millimètres, jusqu'au repère le plus proche."""
    x, y = _milieu(boite(mots))
    return min(
        (
            math.hypot((x - a) * page.largeur, (y - b) * page.hauteur) * _MM
            for r in champ.reperes
            if r.presence != "interdit"
            for m in trouver(page, r.texte, champ.exactitude)
            for a, b in [_milieu(boite(m))]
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
    ligne = _LIGNE * max(ici[3] - ici[1], valeur[3] - valeur[1])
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
    if champ.zone is None or champ.ancre is None:
        return champ.zone
    return deplacer(champ.zone, champ.ancre, page) or champ.zone


def ancre_absente(page: Page, champ: ChampAttendu) -> bool:
    return bool(champ.zone and champ.ancre and not trouver(page, champ.ancre.texte))
