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
_TOTAL = re.compile(
    r"\W*(?:sous[ -]?total|total|totaux|montant total|montant (?:ht|ttc)|net a payer|subtotal"
    r"|amount due)"
    r"(?:[\s():]|general|brut|net|hors taxes?|h\.?t\.?|t\.?t\.?c\.?|tva|a payer|facture|en"
    r"|euros?|eur|f?cfa|xof|€)*(?P<montant>[\d\s.,€-]*)"
)
"""Un total et rien d'autre, sauf son montant : « Total Quartz 5W30 » est un article."""
_REPORT = re.compile(
    r"\W*(?:(?:total )?a reporter|report|carried forward|brought forward)\W*"
    r"(?P<montant>[\d\s.,€-]*)"
)
_NOMBRE = re.compile(r"\d")
_PIED = re.compile(
    r"(?:^|\t)\W*page\s+\d+(?:\s*(?:/|sur|de)\s*\d+)?\W*$|\bau capital (?:social )?de\b"
)
_CHIFFRE_SEUL = re.compile(r"[:\d\s.,€%()-]*(?:f?cfa|xof|eur|euros?)?\W*")
_LARGE = 0.3
"""En part de la largeur. Une ligne plus courte ne dit rien de fiable sur la pente."""
_ESPACE = 1.0
"""En largeurs de signe. Un blanc plus large sépare parfois deux colonnes."""
_PAS, _ESSAIS = 0.001, 50
"""Pentes essayées, jusqu'à 5 % : Kalan a déjà redressé la page."""
_MEME_LIGNE = 0.6
_LIGNES_VIDES = 4.0
"""En hauteurs de ligne. Un blanc plus grand sous la dernière ligne termine le tableau."""
_DETACHE = 2.0
"""En hauteurs de ligne. La suite d'un libellé est plus serrée que cela."""
_MOT = re.compile(r"[^\W\d_]{2,}")
_DEVISE = re.compile(r"\b(?:f?cfa|xof|eur|euros?|ht|ttc)\b")
_MEME_FILET = 0.008
"""En part de la page. Un filet vertical est souvent lu en plusieurs morceaux."""
_COUPURE = 0.03
_BLANC = 0.2
"""En hauteurs de ligne, en plus du plus grand blanc déjà vu entre deux lignes."""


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
        rangees, rang = lire(lues, rang, zones, cadre=bas_du_cadre(page, lues[rang], zones))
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


def porte_un_total(ligne: Ligne) -> bool:
    """Un total à droite d'un autre texte : « Mode de règlement : Chèque   Total HT  30 »."""
    return _porte(_TOTAL, ligne)


def porte_un_report(ligne: Ligne) -> bool:
    return _porte(_REPORT, ligne)


def pied_de_page(ligne: Ligne) -> bool:
    return _PIED.search(ligne.simple) is not None


def _porte(motif: re.Pattern[str], ligne: Ligne) -> bool:
    """Ce libellé, puis son montant et rien d'autre. Sans montant, c'est un titre de colonne."""
    parts = ligne.simple.split("\t")
    return any(
        (lu := motif.fullmatch(part)) is not None
        and all(_CHIFFRE_SEUL.fullmatch(suite) for suite in parts[rang + 1 :])
        and _NOMBRE.search(" ".join([lu["montant"], *parts[rang + 1 :]])) is not None
        for rang, part in enumerate(parts)
    )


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
    fini: Callable[[Ligne], bool] | None = None,
    cadre: float | None = None,
) -> tuple[list[Rangee], int]:
    """`ouvre` : vrai si ces cellules commencent une ligne, d'après celles de la ligne d'avant."""
    premier = lues[entete].mots(0, len(lues[entete].texte))
    ouvre = ouvre or _deux_nombres(zones)
    return suivre(lues, entete + 1, premier, zones, ouvre, fini or _fini, cadre)


def _fini(ligne: Ligne) -> bool:
    return _FIN.match(ligne.simple) is not None or any(
        dit(ligne) for dit in (porte_un_total, porte_un_report, pied_de_page)
    )


def _deux_nombres(zones: Sequence[Zone]) -> Callable[[Cellules, Cellules | None], bool]:
    return lambda cellules, _: nombres(cellules, zones) >= 2


def nombres(cellules: Cellules, zones: Sequence[Zone]) -> int:
    """Colonnes de chiffres remplies."""
    return sum(
        zones[i].role in _CHIFFRES and any(_NOMBRE.search(m.texte) for m in ms)
        for i, ms in cellules.items()
    )


def bas_du_cadre(page: Page, debut: Ligne, zones: Sequence[Zone]) -> float | None:
    """Où finissent les filets verticaux qui séparent les colonnes. Vide sans cadre net.

    Ceux du bloc des totaux descendent parfois plus bas : la moitié des filets doit être d'accord.
    """
    mots = debut.mots(0, len(debut.texte))
    haut, bas = min(m.position[1] for m in mots), max(m.position[3] for m in mots)
    hauteur = bas - haut
    gauche, droite = zones[0].gauche - 0.05, zones[-1].droite + 0.05
    filets = list[list[float]]()
    """Place, haut et bas de chacun."""
    for t in sorted(page.traits, key=lambda t: t.position[1]):
        x, y, _, fin = t.position
        if t.sens != "vertical" or not gauche <= x <= droite or fin <= bas:
            continue
        meme = next(
            (f for f in filets if abs(f[0] - x) <= _MEME_FILET and y - f[2] <= _COUPURE), None
        )
        if meme:
            meme[0], meme[2] = x, max(meme[2], fin)
        elif y <= bas + 2 * hauteur:
            filets.append([x, y, fin])
    if len(filets) < 2:
        return None
    fins = [f[2] for f in filets]
    fin = max(fins, key=lambda b: (sum(abs(b - a) <= hauteur for a in fins), b))
    accord = sum(abs(fin - a) <= hauteur for a in fins)
    return fin if accord >= max(2, len(fins) / 2) else None


class _Forme:
    """Ce que toutes les lignes lues ont en commun."""

    def __init__(self, rangees: Sequence[Rangee], zones: Sequence[Zone]) -> None:
        toutes = range(len(zones))
        self.pleines = {i for i in toutes if all(r.cellules.get(i) for r in rangees)}
        self.chiffrees = {
            i
            for i in toutes
            if zones[i].role in _CHIFFRES
            and not any(_a_un_mot(r.cellules.get(i, ())) for r in rangees)
        }

    def suivie(self, cellules: Cellules) -> bool:
        return self.pleines <= cellules.keys() and not self._mots_deplaces(cellules)

    def etrangere(self, cellules: Cellules, espacee: bool) -> bool:
        """Plusieurs colonnes vides, et « TVA » sous les prix ou un blanc inhabituel au-dessus.

        « Transport 50,00 », serré sous les autres lignes, reste une ligne.
        """
        vides = len(self.pleines - cellules.keys())
        if vides < max(1, round(len(self.pleines) / 3)):
            return False
        return espacee or self._mots_deplaces(cellules)

    def _mots_deplaces(self, cellules: Cellules) -> bool:
        return any(_a_un_mot(cellules.get(i, ())) for i in self.chiffrees)


def _a_un_mot(mots: Sequence[Mot]) -> bool:
    return any(_MOT.search(_DEVISE.sub("", simplifier(m.texte))) for m in mots)


def suivre(
    lues: Sequence[Ligne],
    rang: int,
    premier: Sequence[Mot],
    zones: Sequence[Zone],
    ouvre: Callable[[Cellules, Cellules | None], bool],
    fini: Callable[[Ligne], bool],
    cadre: float | None = None,
) -> tuple[list[Rangee], int]:
    """`premier` : mots juste au-dessus. Un grand blanc sous eux termine le tableau.

    `cadre` : bas du cadre dessiné.
    """
    rangees = list[Rangee]()
    hauteur = max(m.position[3] - m.position[1] for m in premier)
    bas = max(m.position[3] for m in premier)
    avant: dict[int, list[Mot]] | None = None
    detache = False
    blanc = 0.0
    """Le plus grand entre deux lignes déjà gardées."""
    while rang < len(lues):
        ligne = lues[rang]
        mots = ligne.mots(0, len(ligne.texte))
        if fini(ligne) or min(m.position[1] for m in mots) - bas > (_LIGNES_VIDES * hauteur):
            break
        cellules = ranger(mots, zones)
        ici = min(m.position[1] for m in mots) - bas
        # Deux lignes lues au moins : l'écart sous les titres ne suffit pas comme exemple.
        espacee = len(rangees) >= 2 and ici > blanc + _BLANC * hauteur
        if rangees and _dehors(mots, cellules, _Forme(rangees, zones), cadre, espacee):
            suite = _reprise(lues, rang + 1, mots, _Forme(rangees, zones), zones, fini)
            if suite is None:
                break
            bas = max(m.position[3] for m in lues[suite - 1].mots(0, len(lues[suite - 1].texte)))
            rang = suite
            continue
        blanc = max(blanc, ici)
        # Un pied de page, plus loin sous la dernière ligne, n'est la suite d'aucun libellé.
        detache = detache or min(m.position[1] for m in mots) - bas > _DETACHE * hauteur
        bas = max(m.position[3] for m in mots)
        if ouvre(cellules, rangees[-1].cellules if rangees else None):
            if avant:  # Un libellé commencé au-dessus de sa ligne de chiffres.
                cellules = {i: avant.get(i, []) + cellules.get(i, []) for i in avant | cellules}
                avant = None
            rangees.append(Rangee(cellules, bas))
            detache = False
        elif rangees and detache:
            pass
        elif rangees:
            for i, ms in cellules.items():
                rangees[-1].cellules.setdefault(i, []).extend(ms)
        elif len(cellules) == 1 and zones[next(iter(cellules))].role == "designation":
            avant = cellules
        rang += 1
    return rangees, rang


def _dehors(
    mots: Sequence[Mot],
    cellules: Cellules,
    forme: _Forme,
    cadre: float | None,
    espacee: bool,
) -> bool:
    if cadre is not None and sum(_milieu(m) > cadre for m in mots) * 2 > len(mots):
        # Un filet mal lu ne doit pas faire perdre une vraie ligne.
        return not forme.suivie(cellules)
    return forme.etrangere(cellules, espacee)


def _reprise(
    lues: Sequence[Ligne],
    rang: int,
    avant: Sequence[Mot],
    forme: _Forme,
    zones: Sequence[Zone],
    fini: Callable[[Ligne], bool],
) -> int | None:
    """La prochaine ligne qui a la forme des autres : une note au milieu ne coupe pas le tableau."""
    bas = max(m.position[3] for m in avant)
    hauteur = max(m.position[3] - m.position[1] for m in avant)
    for i in range(rang, len(lues)):
        mots = lues[i].mots(0, len(lues[i].texte))
        if fini(lues[i]) or min(m.position[1] for m in mots) - bas > _LIGNES_VIDES * hauteur:
            return None
        cellules = ranger(mots, zones)
        if forme.suivie(cellules) and nombres(cellules, zones):
            return i
        bas = max(m.position[3] for m in mots)
    return None


def ranger(mots: Sequence[Mot], zones: Sequence[Zone]) -> dict[int, list[Mot]]:
    cellules = dict[int, list[Mot]]()
    avant: Mot | None = None
    ici = 0
    for mot in mots:
        # « paquet de 50 » : ce nombre continue le libellé, même s'il est plus près d'« Unité ».
        suite = avant is not None and zones[ici].role == "designation" and _colle(avant, mot)
        if not (suite and _sous_aucun_titre(mot, zones)):
            ici = _place(mot, zones)
        cellules.setdefault(ici, []).append(mot)
        avant = mot
    return cellules


def _colle(avant: Mot, mot: Mot) -> bool:
    """Une espace ordinaire sépare ces deux mots."""
    signe = (avant.position[2] - avant.position[0]) / max(1, len(avant.texte))
    return mot.position[0] - avant.position[2] <= _ESPACE * signe


def _sous_aucun_titre(mot: Mot, zones: Sequence[Zone]) -> bool:
    return all(mot.position[2] <= z.gauche or mot.position[0] >= z.droite for z in zones)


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
