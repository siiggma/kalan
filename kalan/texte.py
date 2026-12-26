"""Texte d'une page, ligne par ligne, avec le lien entre chaque signe et son mot."""

import re
import unicodedata
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass
from difflib import SequenceMatcher

from kalan.modeles import Mot, Page, meme_ligne

_GRAND_ECART = 2.5
"""En hauteurs de ligne. Au-delà, deux mots sont dans deux colonnes."""


def simplifier(texte: str) -> str:
    """Minuscules sans accent. Un signe en donne toujours un seul : les places sont gardées."""
    return "".join(_signe(c) for c in texte)


def _signe(c: str) -> str:
    if c in "’‘`´":
        return "'"
    base = unicodedata.normalize("NFD", c)[0].lower()
    return base if len(base) == 1 else c


@dataclass(frozen=True)
class Ligne:
    page: int
    texte: str
    """Mots séparés par une espace, ou par une tabulation entre deux colonnes."""
    simple: str
    porteurs: Sequence[Mot | None]
    """Le mot de chaque signe."""

    def mots(self, debut: int, fin: int) -> list[Mot]:
        """Mots qui contiennent ces signes, sans doublon et dans l'ordre."""
        return list({m.id: m for m in self.porteurs[debut:fin] if m}.values())


def lignes(page: Page) -> list[Ligne]:
    return list(page.garder("lignes", lambda: _lignes(page)))


def _lignes(page: Page) -> list[Ligne]:
    groupes: list[list[Mot]] = []
    for mot in page.mots:
        if groupes and meme_ligne(groupes[-1][-1], mot):
            groupes[-1].append(mot)
        else:
            groupes.append([mot])
    rapport = page.largeur / page.hauteur if page.hauteur else 1.0
    return [assembler(page.numero, groupe, rapport) for groupe in groupes]


def assembler(page: int, mots: Iterable[Mot], rapport: float) -> Ligne:
    texte, porteurs = "", list[Mot | None]()
    avant: Mot | None = None
    for mot in mots:
        if avant:
            ecart = (mot.position[0] - avant.position[2]) * rapport
            hauteur = avant.position[3] - avant.position[1]
            texte += "\t" if ecart > _GRAND_ECART * hauteur else " "
            porteurs.append(None)
        texte += mot.texte
        porteurs += [mot] * len(mot.texte)
        avant = mot
    return Ligne(page, texte, simplifier(texte), porteurs)


_EXACTITUDES = {"exacte": (0, 1.0), "normale": (6, 0.83), "large": (4, 0.7)}
"""Longueur à partir de laquelle une erreur est permise, et ressemblance demandée."""


def ressemble(a: str, b: str, exactitude: str = "normale") -> bool:
    """Vrai malgré une lettre mal lue. Un mot court doit être exact."""
    if a == b:
        return True
    longueur, note = _EXACTITUDES[exactitude]
    return min(len(a), len(b)) >= longueur and SequenceMatcher(None, a, b).ratio() >= note


def occurrences(
    ligne: str, cherche: str, exactitude: str = "normale"
) -> Iterator[tuple[int, int, bool]]:
    """Début, fin, et vrai si rien n'est mal lu. La ligne et le texte sont déjà simplifiés."""
    mots = [(m.start(), m.end()) for m in re.finditer(r"[^\W_]+", ligne)]
    voulus = re.findall(r"[^\W_]+", cherche)
    if not voulus:
        return
    for i in range(len(mots) - len(voulus) + 1):
        places = mots[i : i + len(voulus)]
        lus = [ligne[a:b] for a, b in places]
        if all(ressemble(a, b, exactitude) for a, b in zip(lus, voulus, strict=True)):
            yield places[0][0], places[-1][1], lus == voulus


def contient(ligne: str, cherche: str) -> bool:
    """Les mots cherchés se suivent dans la ligne, malgré une lettre mal lue."""
    mots, voulus = _mots(ligne), _mots(cherche)
    taille = len(voulus)
    return taille > 0 and any(
        all(ressemble(a, b) for a, b in zip(mots[i : i + taille], voulus, strict=True))
        for i in range(len(mots) - taille + 1)
    )


def _mots(texte: str) -> list[str]:
    return "".join(c if c.isalnum() else " " for c in texte).split()


def ressemblance(a: str, b: str) -> float:
    """De 0 à 1, d'après les lettres à enlever ou à ajouter (distance de Levenshtein).

    Chaque bit de `libres` est une lettre de `a` : une seule addition traite toute la ligne.
    """
    if not a or not b:
        return float(a == b)
    places: dict[str, int] = {}
    for rang, c in enumerate(a):
        places[c] = places.get(c, 0) | 1 << rang
    plein = (1 << len(a)) - 1
    libres = plein
    for c in b:
        communs = libres & places.get(c, 0)
        libres = ((libres + communs) | (libres - communs)) & plein
    return 2 * (len(a) - libres.bit_count()) / (len(a) + len(b))
