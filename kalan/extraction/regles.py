"""Extraction par libellés : la valeur est à droite du libellé, ou juste en dessous.

Les scores sont des ordres de grandeur choisis à la main. Ils seront ajustés avec le jeu de test.
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import regex

from kalan.extraction import dates
from kalan.extraction.conversion import DELAI, convertir
from kalan.manuscrit import A_LIRE
from kalan.modeles import Champ, Mot, Page
from kalan.texte import Ligne, assembler, lignes, ressemble, simplifier
from kalan.types import ChampAttendu, TypeAttendu
from kalan.valeurs import GenreChamp

_A_DROITE, _EN_DESSOUS = 0.95, 0.85
_LIBELLE_MAL_LU = 0.8
_DOUTE = 0.5
PLUSIEURS = "Plusieurs valeurs possibles dans le document"
_LIGNES_DESSOUS = 2

MOTIFS = {
    GenreChamp.NUMERO: r"[^\W_](?:[\w/.\-]*[^\W_])?",
    # Un taux comme « 18 % » n'est pas un montant.
    GenreChamp.MONTANT: r"(?<![\w.,])[+-]?"
    r"(?:\d{1,3}(?:[ .,\u202f\u00a0']\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,3})?)"
    r"(?![\w]|[.,]\d| ?%)",
    GenreChamp.OUI_NON: r"(?<!\w)(?:oui|non|yes|no)(?!\w)",
}
_MONNAIE = re.compile(r"[€$£]|(?<![^\W\d_])(?:F ?CFA|XOF|XAF|EUR|USD)(?!\w)", re.I)
_PREFIXE = re.compile(r"^n[°ºo]\s*(?=\w*\d)", re.I)
_LIAISON = re.compile(r"(?:[\s:=.–—_*]|-(?!\d))*")


@dataclass(frozen=True)
class Libelle:
    ligne: int
    debut: int
    fin: int
    champ: str
    rang: int
    exact: bool


@dataclass(frozen=True)
class _Candidat:
    texte: str
    valeur: str | None
    mots: Sequence[Mot]
    score: float
    rang: int
    raison: str | None = None


class ExtracteurRegles:
    nom = "regles"

    def extraire(self, pages: Sequence[Page], attendu: TypeAttendu) -> list[Champ]:
        lues = [(page, lignes(page)) for page in pages]
        trouves: dict[str, list[_Candidat]] = {c.cle: [] for c in attendu.champs}
        vus: set[str] = set()
        for page, contenu in lues:
            libelles = list(chercher_libelles(contenu, attendu.champs))
            for libelle in libelles:
                vus.add(libelle.champ)
                champ = attendu.champ(libelle.champ)
                assert champ is not None
                if champ.manuscrit:
                    continue
                candidat = _lire_valeur(page, contenu, libelle, libelles, champ)
                if candidat:
                    trouves[champ.cle].append(candidat)
        return [self._conclure(c, trouves[c.cle], c.cle in vus) for c in attendu.champs]

    def _conclure(self, champ: ChampAttendu, candidats: list[_Candidat], vu: bool) -> Champ:
        raison: str | None
        if not candidats:
            if champ.manuscrit:
                raison = A_LIRE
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
        rang = min(c.rang for c in candidats)
        retenus = [c for c in candidats if c.rang == rang]
        meilleur = max(retenus, key=lambda c: (c.valeur is not None, c.score))
        score = meilleur.score
        raison = meilleur.raison
        if len({c.valeur for c in retenus if c.valeur is not None}) > 1:
            score, raison = min(score, _DOUTE), PLUSIEURS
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


def chercher_libelles(
    contenu: Sequence[Ligne], champs: Sequence[ChampAttendu]
) -> Iterator[Libelle]:
    """Le libellé le plus long gagne : « Date » ne prend pas la place de « Date d'échéance »."""
    for numero, ligne in enumerate(contenu):
        mots = [(m.start(), m.end()) for m in re.finditer(r"[^\W_]+", ligne.simple)]
        possibles = [
            Libelle(numero, debut, fin, champ.cle, rang, exact)
            for champ in champs
            for rang, libelle in enumerate(champ.libelles)
            for debut, fin, exact in _occurrences(ligne.simple, mots, simplifier(libelle))
        ]
        possibles.sort(key=lambda x: (x.debut - x.fin, not x.exact, x.rang))
        pris: list[Libelle] = []
        for possible in possibles:
            if all(possible.fin <= p.debut or possible.debut >= p.fin for p in pris):
                pris.append(possible)
        yield from sorted(pris, key=lambda x: x.debut)


def _occurrences(
    ligne: str, mots: list[tuple[int, int]], libelle: str
) -> Iterator[tuple[int, int, bool]]:
    voulus = re.findall(r"[^\W_]+", libelle)
    if not voulus:
        return
    for i in range(len(mots) - len(voulus) + 1):
        places = mots[i : i + len(voulus)]
        lus = [ligne[a:b] for a, b in places]
        if all(ressemble(a, b) for a, b in zip(lus, voulus, strict=True)):
            yield places[0][0], places[-1][1], lus == voulus


def _lire_valeur(
    page: Page,
    contenu: Sequence[Ligne],
    libelle: Libelle,
    libelles: Sequence[Libelle],
    champ: ChampAttendu,
) -> _Candidat | None:
    ligne = contenu[libelle.ligne]
    suivants = [x.debut for x in libelles if x.ligne == libelle.ligne and x.debut >= libelle.fin]
    fin = min(suivants, default=len(ligne.texte))
    facteur = 1.0 if libelle.exact else _LIBELLE_MAL_LU
    trouve = _valeur(ligne, libelle.fin, fin, champ, page.langue, _A_DROITE * facteur, libelle.rang)
    if trouve:
        return trouve
    dessous = _en_dessous(page, contenu, libelle, libelles)
    if dessous is None:
        return None
    return _valeur(
        dessous,
        0,
        len(dessous.texte),
        champ,
        page.langue,
        _EN_DESSOUS * facteur,
        libelle.rang,
    )


def _en_dessous(
    page: Page, contenu: Sequence[Ligne], libelle: Libelle, libelles: Sequence[Libelle]
) -> Ligne | None:
    """Mots placés sous le libellé, dans la même colonne."""
    porteurs = contenu[libelle.ligne].mots(libelle.debut, libelle.fin)
    if not porteurs:
        return None
    gauche, droite = porteurs[0].position[0], porteurs[-1].position[2]
    bas = max(m.position[3] for m in porteurs)
    hauteur = max(m.position[3] - m.position[1] for m in porteurs)
    rapport = page.largeur / page.hauteur if page.hauteur else 1.0
    for numero in range(libelle.ligne + 1, min(libelle.ligne + 1 + _LIGNES_DESSOUS, len(contenu))):
        ligne = contenu[numero]
        occupes = {m.id for x in libelles if x.ligne == numero for m in ligne.mots(x.debut, x.fin)}
        groupes = _colonnes(ligne)
        for groupe in groupes:
            debut, fin = groupe[0].position[0], groupe[-1].position[2]
            proche = groupe[0].position[1] - bas <= 2 * hauteur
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
) -> _Candidat | None:
    liaison = _LIAISON.match(ligne.texte, debut, fin)
    separe = bool(liaison and "\t" in liaison[0])
    debut = liaison.end() if liaison else debut
    # Une valeur ne traverse pas une colonne vide.
    colonne = ligne.texte.find("\t", debut, fin)
    fin = colonne if colonne >= 0 else fin
    place = _reperer(ligne, debut, fin, champ)
    if place is None:
        return None
    if separe and champ.genre is GenreChamp.NUMERO and place[0] != debut:
        # « Client        Dossier 42 » : le numéro appartient à l'autre colonne.
        return None
    texte = ligne.texte[place[0] : place[1]]
    mots = ligne.mots(*place)
    score = min([regle, *(m.score for m in mots if m.score is not None)])
    valeur, raison = convertir(champ, texte, langue)
    if valeur is None:
        return _Candidat(texte, None, mots, 0, rang, raison)
    return _Candidat(texte, valeur, mots, min(score, _DOUTE) if raison else score, rang, raison)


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
        return (debut, debut + len(texte)) if texte else None
    for trouve in re.compile(MOTIFS[champ.genre]).finditer(ligne.texte, debut, fin):
        # Un numéro contient au moins un chiffre : « client » n'en est pas un.
        if any(c.isdigit() for c in trouve[0]):
            return trouve.span()
    return None
