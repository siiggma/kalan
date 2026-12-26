"""Réutilise la place d'une valeur corrigée dans les documents de même présentation.

Rien n'est entraîné : la page corrigée sert de modèle. Les mots imprimés communs aux deux pages
montrent si la présentation est la même, et de combien elle a glissé.
"""

import math
from collections import Counter
from collections.abc import Mapping, Sequence, Set
from dataclasses import dataclass
from statistics import median

from kalan.extraction.conversion import convertir
from kalan.extraction.regles import PLUSIEURS, isoler
from kalan.extraction.reperes import noter
from kalan.modeles import Champ, Document, Mot, Page
from kalan.texte import simplifier
from kalan.types import ChampAttendu, TypeAttendu
from kalan.valeurs import GenreChamp

NOM = "memoire"
A_CONFIRMER = "Place reprise d'une seule correction, à confirmer"
_PART = 0.6
"""Part des mots imprimés retrouvés. En dessous, la présentation est trop différente."""
_MEMES_MOTS, _PART_REDUITE = 0.75, 0.5
"""Un pied de page réécrit déplace ses mots. Si presque tous sont là, moins de places suffisent."""
_REPERES = 5
_GLISSE_X, _GLISSE_Y = 0.03, 0.25
_SCORE, _DOUTE = 0.95, 0.5


@dataclass(frozen=True)
class Exemple:
    """Un document déjà corrigé par une personne."""

    pages: Sequence[Page]
    places: Mapping[str, Sequence[str]]
    """Mots choisis par la personne, pour chaque champ."""


@dataclass(frozen=True)
class _Glissement:
    """Un mot imprimé présent sur les deux pages."""

    x: float
    y: float
    dx: float
    dy: float
    mot: str
    """Sur la nouvelle page."""


@dataclass(frozen=True)
class _Lu:
    texte: str
    valeur: str | None
    raison: str | None
    mots: Sequence[Mot]
    score: float


def completer(document: Document, attendu: TypeAttendu, exemples: Sequence[Exemple]) -> Document:
    """Remplace ce que les règles ont trouvé, là où une personne les a déjà corrigées."""
    pages = [(p, _imprimes(p)) for p in document.pages]
    lus: dict[str, list[_Lu]] = {}
    for exemple in exemples:
        for modele in exemple.pages:
            ici = {
                cle: mots
                for cle, ids in exemple.places.items()
                if (mots := [m for m in modele.mots if m.id in ids])
            }
            choisis = {m.id for mots in ici.values() for m in mots}
            fin = modele.numero == max(p.numero for p in exemple.pages)
            trouvee = _page_semblable(modele, fin, pages, choisis) if ici else None
            if trouvee is None:
                continue
            page, reperes = trouvee
            for cle, mots in ici.items():
                champ = attendu.champ(cle)
                if champ is None or champ.manuscrit:
                    continue
                lu = _relire(champ, mots, reperes, page)
                if lu and (not champ.reperes or noter(page, lu.mots, champ) >= 1):
                    lus.setdefault(cle, []).append(lu)
    champs = [_choisir(c, lus.get(c.cle, [])) for c in document.champs]
    return document.model_copy(update={"champs": champs})


def _choisir(champ: Champ, lus: Sequence[_Lu]) -> Champ:
    valides = [lu for lu in lus if lu.valeur is not None]
    if not valides:
        return champ
    valeurs = Counter(lu.valeur for lu in valides)
    valeur, nombre = valeurs.most_common(1)[0]
    if valeur == champ.valeur:
        return champ
    lu = next(x for x in valides if x.valeur == valeur)
    raison, score = lu.raison, lu.score
    if len(valeurs) > 1:
        raison = PLUSIEURS
    elif nombre == 1 and raison is None:
        raison = A_CONFIRMER
    return champ.model_copy(
        update={
            "texte_lu": lu.texte,
            "valeur": valeur,
            "mots": [m.id for m in lu.mots],
            "modele": NOM,
            "score": round(min(score, _DOUTE) if raison else score, 4),
            "raison": raison,
        }
    )


def _page_semblable(
    modele: Page, fin: bool, pages: Sequence[tuple[Page, Mapping[str, Mot]]], choisis: Set[str]
) -> tuple[Page, list[_Glissement]] | None:
    """La page la plus proche de l'exemple. Un total change de page quand la facture s'allonge."""
    # Une valeur corrigée change d'un document à l'autre : elle n'est pas un repère.
    attendus = {t: m for t, m in _imprimes(modele).items() if m.id not in choisis}
    if len(attendus) < _REPERES:
        return None
    lues = [(p, r) for p, imprimes in pages if (r := _comparer(attendus, imprimes)) is not None]
    derniere = max((p.numero for p, _ in pages), default=0)

    def rang(lue: tuple[Page, list[_Glissement]]) -> tuple[int, bool, bool]:
        numero = lue[0].numero
        # À égalité, la fin d'un document correspond à la fin de l'exemple, puis le même numéro.
        return len(lue[1]), fin and numero == derniere, numero == modele.numero

    return max(lues, key=rang, default=None)


def _comparer(attendus: Mapping[str, Mot], presents: Mapping[str, Mot]) -> list[_Glissement] | None:
    """Vide si la présentation est différente, ou s'il y a trop peu de mots pour le dire."""
    communs = []
    for texte, mot in attendus.items():
        autre = presents.get(texte)
        if autre is None:
            continue
        (x, y), (a, b) = _centre(mot), _centre(autre)
        if abs(a - x) <= _GLISSE_X and abs(b - y) <= _GLISSE_Y:
            communs.append(_Glissement(x, y, a - x, b - y, autre.id))
    memes = len(attendus.keys() & presents.keys()) / len(attendus) if attendus else 0
    part = _PART_REDUITE if memes >= _MEMES_MOTS else _PART
    if len(communs) < _REPERES or len(communs) / len(attendus) < part:
        return None
    return communs


def _imprimes(page: Page) -> dict[str, Mot]:
    """Mots sans chiffre, assez longs, et présents une seule fois : ils ne trompent pas."""
    mots = [(simplifier(m.texte).strip(" :.,;*"), m) for m in page.mots if not m.manuscrit]
    nombres = Counter(texte for texte, _ in mots)
    return {
        texte: mot
        for texte, mot in mots
        if nombres[texte] == 1
        and len(texte) >= 3
        and any(c.isalpha() for c in texte)
        and not any(c.isdigit() for c in texte)
    }


def _centre(mot: Mot) -> tuple[float, float]:
    g, h, d, b = mot.position
    return (g + d) / 2, (h + b) / 2


def _relire(
    champ: ChampAttendu, modeles: Sequence[Mot], communs: Sequence[_Glissement], page: Page
) -> _Lu | None:
    gauche = min(m.position[0] for m in modeles)
    haut = min(m.position[1] for m in modeles)
    droite = max(m.position[2] for m in modeles)
    bas = max(m.position[3] for m in modeles)
    x, y = (gauche + droite) / 2, (haut + bas) / 2
    # Une facture plus longue décale le bas de page, pas le haut : seuls les mots proches comptent.
    proches = sorted(communs, key=lambda c: math.hypot((c.x - x) / 10, c.y - y))[:_REPERES]
    dx, dy = median(c.dx for c in proches), median(c.dy for c in proches)
    bornes = {c.mot for c in communs}
    if champ.genre is GenreChamp.TEXTE:
        # « EXEMPLE - 2 rue du Port » : un tiret seul sépare le nom de l'adresse.
        bornes |= {m.id for m in page.mots if _est_un_signe(m)}
    elif champ.genre is GenreChamp.NUMERO:
        # « Contrat : 100003 » : le deux-points n'est pas dans le numéro. « 12 - 34 » reste entier.
        bornes |= {m.id for m in page.mots if _est_un_signe(m) and not set(m.texte) <= set("-/.")}
    mots = _dans(page, (gauche + dx, haut + dy, droite + dx, bas + dy), bornes)
    if champ.genre is GenreChamp.NUMERO:
        mots = _sans_signes_autour(mots)
    if not mots:
        return None
    texte = isoler(champ.genre, " ".join(m.texte for m in mots))
    valeur, raison = convertir(champ, texte, page.langue)
    score = min([_SCORE, *(m.score for m in mots if m.score is not None)])
    return _Lu(texte, valeur, raison, mots, score)


def _est_un_signe(mot: Mot) -> bool:
    return not any(c.isalnum() for c in mot.texte)


def _sans_signes_autour(mots: Sequence[Mot]) -> list[Mot]:
    pleins = [i for i, m in enumerate(mots) if not _est_un_signe(m)]
    return list(mots[pleins[0] : pleins[-1] + 1]) if pleins else []


def _dans(page: Page, zone: tuple[float, float, float, float], reperes: Set[str]) -> list[Mot]:
    """Mots de la zone, et leurs voisins de ligne : la nouvelle valeur peut être plus longue."""
    gauche, haut, droite, bas = zone
    rapport = page.hauteur / page.largeur if page.largeur else 1.0
    ligne = [m for m in page.mots if haut <= _centre(m)[1] <= bas and m.id not in reperes]
    pris = [m for m in ligne if m.position[0] < droite and m.position[2] > gauche]
    espace = 0.6 * (bas - haut) * rapport
    avance = bool(pris)
    while avance:
        avance = False
        debut, fin = min(m.position[0] for m in pris), max(m.position[2] for m in pris)
        for mot in ligne:
            a_droite = 0 <= mot.position[0] - fin <= espace
            a_gauche = 0 <= debut - mot.position[2] <= espace
            if mot not in pris and (a_droite or a_gauche):
                pris.append(mot)
                avance = True
                break
    return [m for m in page.mots if m in pris]
