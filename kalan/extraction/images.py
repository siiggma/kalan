"""Valeurs que le texte ne dit pas : une case cochée, une signature présente ou absente.

Une marque faite à la main passe toujours par une personne : aucune de ces réponses n'est sûre.
"""

from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, replace

from kalan.extraction import reperes
from kalan.extraction.candidat import DOUTE, Candidat
from kalan.extraction.zone import dans_la_zone, exclue
from kalan.modeles import Case, Mot, Page
from kalan.texte import Ligne, occurrences, simplifier
from kalan.types import ChampAttendu, ParCase, ParSignature
from kalan.valeurs import GenreChamp

CASE_LUE = "Case lue sur l'image, à confirmer"
CASE_DOUTEUSE = "Case peu lisible, à confirmer"
SANS_CASE = "Aucune case trouvée près de ce texte"
AUCUNE_COCHEE = "Aucune case n'est cochée"
SIGNATURE = "Signature cherchée sur l'image, à confirmer"
SANS_PLACE = "Tracer la zone de la signature, ou donner un repère"
SANS_IMAGE = "L'image de cette page n'a pas été regardée : la lire à nouveau"
MAUVAIS_GENRE = "Une case se lit pour une liste, ou pour « oui ou non »"
_LOIN = 3.0
"""En hauteurs du texte, entre une case et son texte."""
_MEME_LIGNE = 0.7
_DESSOUS = 3.0
_MM = 25.4 / 72
_Texte = tuple[str, Sequence[Mot]]
"""Une réponse possible, et les mots qui l'écrivent."""


@dataclass(frozen=True)
class _Option:
    valeur: str
    texte: str
    mots: Sequence[Mot]
    case: Case | None


def chercher(
    lues: Iterable[tuple[Page, Sequence[Ligne]]],
    champ: ChampAttendu,
    voulue: ParCase | ParSignature,
) -> list[Candidat]:
    trouves = []
    for page, contenu in lues:
        if not page.dessins_lus:
            trouves.append(Candidat("", None, (), 0, 0, SANS_IMAGE, page=page.numero))
            continue
        if isinstance(voulue, ParCase):
            lus = _cases(page, contenu, champ, voulue)
        else:
            lus = _signature(page, champ, voulue)
        trouves += [replace(c, page=page.numero) for c in lus]
    if isinstance(voulue, ParSignature):
        # Une page sans signature ne contredit pas la page signée. Une page non lue, si.
        for valeur in ("oui", None, "non"):
            if memes := [c for c in trouves if c.valeur == valeur]:
                return memes[:1]
    return [c for c in trouves if c.valeur is not None] or trouves


def _cases(
    page: Page, contenu: Sequence[Ligne], champ: ChampAttendu, voulue: ParCase
) -> list[Candidat]:
    if champ.genre is GenreChamp.LISTE:
        choix = {option: [option] for option in champ.options}
        return _parmi(_options(page, _places(page, contenu, choix, champ), voulue))
    if champ.genre is not GenreChamp.OUI_NON:
        return [Candidat("", None, (), 0, 0, MAUVAIS_GENRE)]
    libelles = voulue.libelles or champ.libelles
    seuls = _places(page, contenu, {"oui": libelles}, champ)
    if options := [o for o in _options(page, seuls, voulue) if o.case]:
        etats = {True: "oui", False: "non", None: None}
        return [_candidat(o, etats[o.case.cochee]) for o in options if o.case]
    reponses = _places(page, contenu, {"oui": ["oui"], "non": ["non"]}, champ)
    if seuls:
        reponses = _pres_de([mots for _, mots in seuls], reponses)
    return _parmi(_options(page, reponses, voulue))


def _pres_de(libelles: Sequence[Sequence[Mot]], reponses: Sequence[_Texte]) -> list[_Texte]:
    """Un formulaire a une ligne « Oui, Non » par question : garde celles de cette question."""
    gardes = []
    for libelle in libelles:
        _, h, d, b = reperes.boite(libelle)
        boites = [(x, reperes.boite(x[1])) for x in reponses]
        ligne = [(x, p) for x, p in boites if h < (p[1] + p[3]) / 2 < b and p[0] >= d - (b - h)]
        dessous = [(x, p) for x, p in boites if b <= (p[1] + p[3]) / 2 < b + _DESSOUS * (b - h)]
        for valeur in ("oui", "non"):
            # Deux questions sont parfois sur la même ligne : la réponse la plus proche compte.
            proches = [(p[1], p[0], x) for x, p in ligne or dessous if x[0] == valeur]
            gardes += [min(proches, key=lambda t: (not ligne and t[0], t[1]))[2]] if proches else []
    return gardes


def _parmi(options: Sequence[_Option]) -> list[Candidat]:
    """La réponse est l'option cochée. Plusieurs options cochées sont toutes rendues."""
    if not options:
        return []
    cochees = [o for o in options if o.case and o.case.cochee]
    if cochees:
        return [_candidat(o, o.valeur) for o in cochees]
    if any(o.case is None or o.case.cochee is None for o in options):
        douteuse = next(o for o in options if o.case is None or o.case.cochee is None)
        return [_candidat(douteuse, None)]
    return [Candidat("", None, options[0].mots, 0, 0, AUCUNE_COCHEE)]


def _candidat(option: _Option, valeur: str | None) -> Candidat:
    if valeur is None:
        raison = SANS_CASE if option.case is None else CASE_DOUTEUSE
        return Candidat(option.texte, None, option.mots, 0, 0, raison)
    return Candidat(option.texte, valeur, option.mots, DOUTE, 0, CASE_LUE)


def _places(
    page: Page, contenu: Sequence[Ligne], choix: dict[str, list[str]], champ: ChampAttendu
) -> list[_Texte]:
    zone = reperes.zone_sur(page, champ)
    trouves = [
        (valeur, mots)
        for valeur, textes in choix.items()
        for mots in _textes(page, contenu, textes, champ)
        if dans_la_zone(mots, zone) and not exclue(page, mots, champ)
    ]
    pris = [{m.id for m in mots} for _, mots in trouves]
    # « Salarié » est aussi écrit dans « Non salarié ».
    return [t for t, ici in zip(trouves, pris, strict=True) if not any(ici < p for p in pris)]


def _options(page: Page, trouves: Sequence[_Texte], voulue: ParCase) -> list[_Option]:
    """Chaque texte trouvé, avec sa case."""
    cotes = ("gauche", "droite") if voulue.cote == "auto" else (voulue.cote,)
    essais = [
        [(_case(page, mots, cote), valeur, mots) for valeur, mots in trouves] for cote in cotes
    ]
    # Une page met toutes ses cases du même côté : « ☐ Oui  ☒ Non » se lit par la gauche.
    meilleur = min(essais, key=lambda e: (-sum(c is not None for c, *_ in e), _total(e)))
    return [
        _Option(valeur, " ".join(m.texte for m in mots), mots, trouvee[1] if trouvee else None)
        for trouvee, valeur, mots in meilleur
    ]


def _total(essai: Sequence[tuple[tuple[float, Case] | None, str, Sequence[Mot]]]) -> float:
    return sum(trouvee[0] for trouvee, *_ in essai if trouvee)


def _textes(
    page: Page, contenu: Sequence[Ligne], textes: Sequence[str], champ: ChampAttendu
) -> Iterator[list[Mot]]:
    for texte in textes:
        voulu, vus = simplifier(texte), set[str]()
        for ligne in contenu:
            for debut, fin, _ in occurrences(ligne.simple, voulu, champ.exactitude):
                mots = ligne.mots(debut, fin)
                vus |= {m.id for m in mots}
                yield mots
        # L'OCR lit parfois la case comme une lettre collée au texte : « XOui », « OMarié ».
        for mot in page.mots:
            lu = simplifier(mot.texte).strip(" .:;,()[]")
            if mot.id not in vus and lu[1:] == voulu and any(_touche(c, mot) for c in page.cases):
                yield [mot]


def _touche(case: Case, mot: Mot) -> bool:
    (g, h, d, b), (x0, y0, x1, y1) = case.position, mot.position
    return g < x1 and d > x0 and h < y1 and b > y0


def _case(page: Page, mots: Sequence[Mot], cote: str) -> tuple[float, Case] | None:
    """La case la plus proche de ce côté, sur la même ligne, avec sa distance."""
    g, h, d, b = reperes.boite(mots)
    hauteur = b - h
    rapport = page.largeur / page.hauteur if page.hauteur else 1.0
    possibles = []
    for case in page.cases:
        x0, y0, x1, y1 = case.position
        if abs((y0 + y1) / 2 - (h + b) / 2) > _MEME_LIGNE * max(hauteur, y1 - y0):
            continue
        # Le milieu de la case doit être hors du texte, ou tout au bord.
        a_gauche = (x0 + x1) / 2 < g + (d - g) / 4
        if cote == "gauche" and a_gauche:
            distance = max(0.0, g - x1)
        elif cote == "droite" and (x0 + x1) / 2 > d - (d - g) / 4:
            distance = max(0.0, x0 - d)
        else:
            continue
        if distance * rapport <= _LOIN * hauteur:
            possibles.append((distance, case))
    return min(possibles, key=lambda x: x[0], default=None)


def _signature(page: Page, champ: ChampAttendu, voulue: ParSignature) -> list[Candidat]:
    """« oui » ou « non » pour cette page. Un tampon compte aussi : seule une personne sait."""
    zone = reperes.zone_sur(page, champ)
    if zone is None:
        if all(r.presence == "interdit" for r in champ.reperes):
            return [Candidat("", None, (), 0, 0, SANS_PLACE)]
        if not reperes.un_repere_present(page, champ):
            return []
    for rang, place in enumerate(page.encres, 1):
        if (place[2] - place[0]) * page.largeur * _MM < voulue.largeur:
            continue
        ici = [Mot(id=f"p{page.numero}e{rang}", texte="", position=place, score=None)]
        if not dans_la_zone(ici, zone) or exclue(page, ici, champ):
            continue
        if reperes.noter(page, ici, champ) > 0:
            return [Candidat("", "oui", (), DOUTE, 0, SIGNATURE)]
    return [Candidat("", "non", (), DOUTE, 0, SIGNATURE)]
