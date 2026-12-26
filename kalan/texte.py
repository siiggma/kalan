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
    for mot in (m for m in page.mots if m.vertical is None):
        if groupes and meme_ligne(groupes[-1][-1], mot):
            groupes[-1].append(mot)
        else:
            groupes.append([mot])
    groupes += _couches(page)
    rapport = page.largeur / page.hauteur if page.hauteur else 1.0
    return [assembler(page.numero, groupe, rapport) for groupe in groupes]


def _couches(page: Page) -> list[list[Mot]]:
    """Lignes couchées. Un PDF range parfois leurs mots dans le désordre."""
    groupes: list[list[Mot]] = []
    couches = [m for m in page.mots if m.vertical]
    couches.sort(key=lambda m: -m.position[3] if m.vertical == "monte" else m.position[1])
    for mot in couches:
        suite = next((g for g in groupes if meme_ligne(g[-1], mot)), None)
        if suite:
            suite.append(mot)
        else:
            groupes.append([mot])
    return groupes


def assembler(page: int, mots: Iterable[Mot], rapport: float) -> Ligne:
    texte, porteurs = "", list[Mot | None]()
    avant: Mot | None = None
    for mot in mots:
        if avant:
            ecart, hauteur = _ecart(avant, mot, rapport)
            texte += "\t" if ecart > _GRAND_ECART * hauteur else " "
            porteurs.append(None)
        texte += mot.texte
        porteurs += [mot] * len(mot.texte)
        avant = mot
    return Ligne(page, texte, simplifier(texte), porteurs)


def _ecart(avant: Mot, mot: Mot, rapport: float) -> tuple[float, float]:
    """Espace entre deux mots et hauteur des lettres, dans le sens de la lecture."""
    a, b = avant.position, mot.position
    if avant.vertical is None:
        return (b[0] - a[2]) * rapport, a[3] - a[1]
    return a[1] - b[3] if avant.vertical == "monte" else b[1] - a[3], (a[2] - a[0]) * rapport


_EXACTITUDES = {"exacte": (0, 1.0), "normale": (6, 0.83), "large": (4, 0.7)}
"""Longueur à partir de laquelle une erreur est permise, et ressemblance demandée."""


def ressemble(a: str, b: str, exactitude: str = "normale") -> bool:
    """Vrai malgré une lettre mal lue. Un mot court doit être exact."""
    if a == b:
        return True
    longueur, note = _EXACTITUDES[exactitude]
    return min(len(a), len(b)) >= longueur and SequenceMatcher(None, a, b).ratio() >= note


_LIENS = {*"a au aux d de des du en et l la le les of the".split()}
"""Mots qui changent d'un document à l'autre sans changer le sens d'un libellé."""
_NUMERO = {"no", "nr", "num", "numero"}
_COLLES = 6
"""Signes. En dessous, deux mots collés peuvent donner un autre mot."""


def occurrences(
    ligne: str, cherche: str, exactitude: str = "normale"
) -> Iterator[tuple[int, int, bool]]:
    """Début, fin, et vrai si rien n'est mal lu. La ligne et le texte sont déjà simplifiés."""
    mots = [(m.start(), m.end()) for m in re.finditer(r"[^\W_]+", ligne)]
    voulus = re.findall(r"[^\W_]+", cherche)
    if not voulus:
        return
    trouve = False
    for i in range(len(mots) - len(voulus) + 1):
        places = mots[i : i + len(voulus)]
        lus = [ligne[a:b] for a, b in places]
        if all(ressemble(a, b, exactitude) for a, b in zip(lus, voulus, strict=True)):
            trouve = True
            yield places[0][0], places[-1][1], lus == voulus
    if not trouve and exactitude != "exacte":
        yield from _presque(ligne, mots, voulus, exactitude)


def _presque(
    ligne: str, mots: Sequence[tuple[int, int]], voulus: Sequence[str], exactitude: str
) -> Iterator[tuple[int, int, bool]]:
    """Le même libellé avec des mots collés ou coupés, ou un petit mot en plus ou en moins."""
    colle, utiles = "".join(voulus), _utiles(voulus)
    lus = [ligne[a:b] for a, b in mots]
    fin = 0
    for i in range(len(mots)):
        if i < fin:
            continue
        for n in range(min(len(voulus) + 2, len(mots) - i), 0, -1):
            ici = lus[i : i + n]
            if "\t" in ligne[mots[i][0] : mots[i + n - 1][1]]:
                # Deux colonnes ne font pas un seul libellé.
                continue
            if len(colle) >= _COLLES and "".join(ici) == colle:
                exact = True
            elif (memes := _memes_mots(ici, utiles, exactitude)) is not None:
                exact = memes
            else:
                continue
            yield mots[i][0], mots[i + n - 1][1], exact
            fin = i + n
            break


def _utiles(mots: Sequence[str]) -> list[str]:
    return ["n" if m in _NUMERO else m for m in mots if m not in _LIENS]


def _memes_mots(lus: Sequence[str], voulus: Sequence[str], exactitude: str) -> bool | None:
    """Vrai si tout est bien lu, faux si un mot est mal lu ou manque, vide si c'est autre chose."""
    if len(voulus) < 2 or lus[0] in _LIENS or lus[-1] in _LIENS:
        return None
    ici = _utiles(lus)
    if len(ici) == len(voulus):
        if all(ressemble(a, b, exactitude) for a, b in zip(ici, voulus, strict=True)):
            return ici == list(voulus)
        return None
    court, long = sorted((ici, list(voulus)), key=len)
    if exactitude != "large" or len(long) - len(court) != 1 or len(long) < 3:
        return None
    # Un mot de trop ou de moins, jamais au début : il porte le sens du libellé.
    if any(court == long[:i] + long[i + 1 :] for i in range(1, len(long))):
        return False
    return None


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
