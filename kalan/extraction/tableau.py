"""Lignes d'un tableau, trouvées par la position des mots sous son en-tête.

L'en-tête donne les colonnes : aucun modèle n'est nécessaire, et chaque cellule garde ses mots.
"""

import re
from collections import Counter
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from statistics import median

from kalan.modeles import Cellule, Colonne, Mot, Page, Tableau
from kalan.texte import Ligne, assembler, lignes, simplifier

_ENTETES: dict[str, str] = {
    "designation": r"designations?|libelles?|descriptions?|articles?|produits?|prestations?"
    r"|intitules?|natures?|details?|services?|items?|products?",
    "reference": r"ref|references?|codes?|sku",
    "quantite": r"qtes?|qts?|quantites?|nombres?|nb|qty|quantity",
    "unite": r"unites?|u|unit",
    "prix_unitaire": r"p\.?u\.?|prix|tarif|price",
    "taux_tva": r"tva|taux|vat",
    "remise": r"remises?|rem|discount",
    "montant": r"montants?|total|totaux|tot|sommes?|amount",
}
_ACCESSOIRES = re.compile(r"ht|ttc|h\.t\.?|unitaire|unit|de|du|la|des|%|€|eur|n|no|en|line|net")
_MOTIFS = {role: re.compile(motif) for role, motif in _ENTETES.items()}
_CHIFFRES = frozenset({"quantite", "prix_unitaire", "taux_tva", "remise", "montant"})
_FIN = re.compile(
    r"^\W*(?:sous[ -]?total|total|totaux|montant (?:total|ht|ttc|tva|hors)|net a payer|tva\b"
    r"|reste|deja|acompte|a payer|base|report|subtotal|amount due|conditions?|mode de|iban"
    r"|reglement|arret)"
)
_NOMBRE = re.compile(r"\d")
_LARGE = 0.3
"""En part de la largeur. Une ligne plus courte ne dit rien de fiable sur la pente."""
_PAS, _ESSAIS = 0.001, 50
"""Pentes essayées, jusqu'à 5 % : Kalan a déjà redressé la page."""
_MEME_LIGNE = 0.6
_LIGNES_VIDES = 4.0
"""En hauteurs de ligne. Un blanc plus grand sous la dernière ligne termine le tableau."""


@dataclass
class Zone:
    role: str
    titre: str
    gauche: float
    droite: float
    cle: str | None = None
    """Colonne réglée par une personne."""


Cellules = Mapping[int, Sequence[Mot]]
"""Mots de chaque colonne remplie."""


@dataclass
class Rangee:
    cellules: dict[int, list[Mot]] = field(default_factory=dict)
    bas: float = 0.0


def chercher(pages: Sequence[Page]) -> list[Tableau]:
    """Un tableau sans en-tête connu n'est pas rendu : ses colonnes seraient devinées."""
    return [t for page in pages for t in _dans(page)]


def _dans(page: Page) -> list[Tableau]:
    lues, trouves, rang = redresser(page), list[Tableau](), 0
    while rang < len(lues):
        zones = _colonnes(lues[rang])
        if zones is None:
            rang += 1
            continue
        rangees, rang = lire(lues, rang, zones)
        if rangees:
            trouves.append(assembler_tableau(page.numero, zones, rangees))
    return trouves


def redresser(page: Page) -> list[Ligne]:
    """Sur une photo, une ligne penche encore un peu : ses deux bouts semblent sur deux lignes."""
    lues = lignes(page)
    if not page.mots or not page.hauteur:
        return lues
    pentes = list[float]()
    for ligne in lues:
        mots = ligne.mots(0, len(ligne.texte))
        large = mots[-1].position[0] - mots[0].position[0]
        if large > _LARGE:
            pentes.append((_milieu(mots[-1]) - _milieu(mots[0])) / large)
    # Très penchée, une page n'a plus que des bouts de lignes.
    pente = median(pentes) if len(pentes) >= 3 else _pente(page.mots)
    rangees = list[list[Mot]]()
    # Le milieu de chaque mot, ramené au bord gauche de la page.
    places = {m.id: _milieu(m) - pente * m.position[0] for m in page.mots}
    for mot in sorted(page.mots, key=lambda m: places[m.id]):
        hauteur = mot.position[3] - mot.position[1]
        if rangees and places[mot.id] - places[rangees[-1][0].id] < _MEME_LIGNE * hauteur:
            rangees[-1].append(mot)
        else:
            rangees.append([mot])
    rapport = page.largeur / page.hauteur
    return [
        assembler(page.numero, sorted(r, key=lambda m: m.position[0]), rapport) for r in rangees
    ]


def _pente(mots: Sequence[Mot]) -> float:
    """La pente qui range le mieux les mots sur des lignes nettes. Nulle quand rien ne penche."""
    cran = median(m.position[3] - m.position[1] for m in mots) / 3 or 1.0

    def nettete(pente: float) -> int:
        rangs = Counter(round((_milieu(m) - pente * m.position[0]) / cran) for m in mots)
        # Une ligne à cheval sur deux rangs compte autant qu'une ligne bien centrée.
        return sum(n * (n + rangs.get(r + 1, 0)) for r, n in rangs.items())

    essais = [i * _PAS for i in range(-_ESSAIS, _ESSAIS + 1)]
    return max(essais, key=lambda p: (nettete(p), -abs(p)))


def _milieu(mot: Mot) -> float:
    return (mot.position[1] + mot.position[3]) / 2


def groupes(ligne: Ligne) -> list[list[Mot]]:
    """Les mots de chaque colonne, coupés aux grands blancs."""
    rendus, debut = list[list[Mot]](), 0
    for part in ligne.texte.split("\t"):
        rendus.append(ligne.mots(debut, debut + len(part)))
        debut += len(part) + 1
    return rendus


def _role(mot: str) -> str | None:
    net = simplifier(mot).strip(" .:°()/*")
    return next((r for r, m in _MOTIFS.items() if m.fullmatch(net)), None)


def _colonnes(ligne: Ligne) -> list[Zone] | None:
    zones, inconnus = list[Zone](), 0
    for groupe in groupes(ligne):
        for titre in _titres(groupe):
            role = next((r for m in titre if (r := _role(m.texte))), None)
            if role is None:
                inconnus += 1
            texte = " ".join(m.texte for m in titre)
            zones.append(Zone(role or "", texte, titre[0].position[0], titre[-1].position[2]))
    roles = {z.role for z in zones} - {""}
    if len(roles) < 3 or inconnus > len(roles) or _FIN.match(ligne.simple):
        return None
    if any(_NOMBRE.search(z.titre) for z in zones):
        return None
    return zones


def _titres(groupe: Sequence[Mot]) -> list[list[Mot]]:
    """« Qté Unité P.U. HT » donne trois titres, même quand les blancs sont petits."""
    titres = list[list[Mot]]()
    for mot in groupe:
        net = simplifier(mot.texte).strip(" .:°()/*")
        suite = titres and (
            _role(mot.texte) is None
            or _ACCESSOIRES.fullmatch(net) is not None
            or _role(titres[-1][-1].texte) in {_role(mot.texte), "taux_tva"}
            or (_role(titres[-1][0].texte) in {"prix_unitaire", "montant"} and net in {"unite"})
        )
        if suite:
            titres[-1].append(mot)
        else:
            titres.append([mot])
    return titres


def lire(
    lues: Sequence[Ligne],
    entete: int,
    zones: Sequence[Zone],
    ouvre: Callable[[Cellules, Cellules | None], bool] | None = None,
    fini: Callable[[Ligne], bool] = lambda ligne: _FIN.match(ligne.simple) is not None,
) -> tuple[list[Rangee], int]:
    """`ouvre` : vrai si ces cellules commencent une ligne, d'après celles de la ligne d'avant."""
    premier = lues[entete].mots(0, len(lues[entete].texte))
    return suivre(lues, entete + 1, premier, zones, ouvre or _deux_nombres(zones), fini)


def _deux_nombres(zones: Sequence[Zone]) -> Callable[[Cellules, Cellules | None], bool]:
    return lambda cellules, _: nombres(cellules, zones) >= 2


def nombres(cellules: Cellules, zones: Sequence[Zone]) -> int:
    """Colonnes de chiffres remplies."""
    return sum(
        zones[i].role in _CHIFFRES and any(_NOMBRE.search(m.texte) for m in ms)
        for i, ms in cellules.items()
    )


def suivre(
    lues: Sequence[Ligne],
    rang: int,
    premier: Sequence[Mot],
    zones: Sequence[Zone],
    ouvre: Callable[[Cellules, Cellules | None], bool],
    fini: Callable[[Ligne], bool],
) -> tuple[list[Rangee], int]:
    """`premier` : mots juste au-dessus. Un grand blanc sous eux termine le tableau."""
    rangees = list[Rangee]()
    hauteur = max(m.position[3] - m.position[1] for m in premier)
    bas = max(m.position[3] for m in premier)
    avant: dict[int, list[Mot]] | None = None
    while rang < len(lues):
        ligne = lues[rang]
        mots = ligne.mots(0, len(ligne.texte))
        if fini(ligne) or min(m.position[1] for m in mots) - bas > (_LIGNES_VIDES * hauteur):
            break
        cellules = ranger(mots, zones)
        bas = max(m.position[3] for m in mots)
        if ouvre(cellules, rangees[-1].cellules if rangees else None):
            if avant:  # Un libellé commencé au-dessus de sa ligne de chiffres.
                cellules = {i: avant.get(i, []) + cellules.get(i, []) for i in avant | cellules}
                avant = None
            rangees.append(Rangee(cellules, bas))
        elif rangees:
            for i, ms in cellules.items():
                rangees[-1].cellules.setdefault(i, []).extend(ms)
        elif len(cellules) == 1 and zones[next(iter(cellules))].role == "designation":
            avant = cellules
        rang += 1
    return rangees, rang


def ranger(mots: Sequence[Mot], zones: Sequence[Zone]) -> dict[int, list[Mot]]:
    cellules = dict[int, list[Mot]]()
    for mot in mots:
        cellules.setdefault(_place(mot, zones), []).append(mot)
    return cellules


def _place(mot: Mot, zones: Sequence[Zone]) -> int:
    """La colonne sous laquelle est le mot. Un libellé dépasse souvent de son titre."""
    gauche, _, droite, _ = mot.position
    communs = [min(droite, z.droite) - max(gauche, z.gauche) for z in zones]
    if max(communs) > 0:
        return communs.index(max(communs))
    ecarts = [
        0.0
        if z.role == "designation" and not _NOMBRE.search(mot.texte) and _avant(mot, i, zones)
        else -communs[i]
        for i, z in enumerate(zones)
    ]
    return ecarts.index(min(ecarts))


def _avant(mot: Mot, rang: int, zones: Sequence[Zone]) -> bool:
    """Vrai entre le titre du libellé et la colonne suivante."""
    suite = zones[rang + 1].gauche if rang + 1 < len(zones) else 1.0
    return zones[rang].gauche < mot.position[2] < suite


def assembler_tableau(page: int, zones: Sequence[Zone], rangees: Sequence[Rangee]) -> Tableau:
    return Tableau(
        page=page,
        colonnes=[Colonne(titre=z.titre, role=z.role or None) for z in zones],
        lignes=[[cellule(r.cellules.get(i, [])) for i in range(len(zones))] for r in rangees],
    )


def cellule(mots: Sequence[Mot]) -> Cellule:
    if not mots:
        return Cellule(texte="", position=None, score=None)
    scores = [m.score for m in mots if m.score is not None]
    p = [m.position for m in mots]
    return Cellule(
        texte=" ".join(m.texte for m in mots),
        position=(
            min(x[0] for x in p),
            min(x[1] for x in p),
            max(x[2] for x in p),
            max(x[3] for x in p),
        ),
        score=min(scores) if scores else None,
    )
