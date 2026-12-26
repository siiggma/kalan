"""À partir des mots choisis sur un document d'exemple, propose un genre et un libellé.

Rien n'est deviné : un libellé n'est proposé que si les règles retrouvent la même valeur avec lui.
"""

import re
from collections.abc import Collection, Iterator, Sequence
from itertools import islice

from pydantic import BaseModel

from kalan.extraction import dates
from kalan.extraction.conversion import convertir
from kalan.extraction.regles import MOTIFS, ExtracteurRegles, est_monnaie, isoler
from kalan.modeles import Mot, Page
from kalan.texte import Ligne, assembler, lignes
from kalan.types import ChampAttendu, Cote, TypeAttendu
from kalan.valeurs import GenreChamp

_MOTS_MAX = 6
_COTE: Cote = "auto"
_GAUCHE: Cote = "gauche"
_LIGNES_DESSUS = 3
_GROUPES = re.compile(r"\d{1,3}(?:[ .\u202f\u00a0']\d{3})+")
_DECIMALES = re.compile(r"\d[.,]\d{2}(?!\d)")
_LIAISONS = {"à", "au", "aux", "de", "des", "du", "en", "et", "la", "le", "les", "of", "the", "to"}
_CODE = re.compile(r"(?=.*\d)[\w/.\-]+")


class Proposition(BaseModel):
    texte: str
    """Texte imprimé, sans la monnaie ni le « n° » collés à la valeur."""
    genre: GenreChamp
    valeur: str | None
    raison: str | None = None
    libelle: str | None = None
    """Vide : aucun texte voisin ne suffit. Seule la place sert alors."""
    cote: Cote = "auto"
    """« gauche » : la valeur est à gauche de son libellé."""
    voisin: str | None = None
    """Texte le plus proche, pour nommer le champ. Il ne sert pas à chercher la valeur."""
    mots: list[str] = []
    """Mots de la valeur : sans le libellé pris dans le même cadre."""


def proposer(
    pages: Sequence[Page],
    mots: Collection[str],
    genre: GenreChamp | None = None,
    entier: bool = False,
) -> Proposition | None:
    """`genre` : celui choisi par la personne. Vide si aucun mot n'est connu.

    `entier` : un seul mot choisi vaut pour toute la valeur, comme « 250,00 » dans « 1 250,00 ».
    """
    page = next((p for p in pages if any(m.id in mots for m in p.mots)), None)
    if page is None:
        return None
    choisis = _sans_libelle([m for m in page.mots if m.id in mots], genre, page.langue)
    if entier and len(choisis) == 1:
        choisis = _completer(page, choisis[0], genre)
    mots = [m.id for m in choisis]
    brut = " ".join(m.texte for m in choisis)
    genre = genre or deviner(brut, page.langue)
    texte = isoler(genre, brut)
    valeur, raison = convertir(_champ(genre, []), texte, page.langue)
    essais = list(_libelles(page, choisis))
    a_droite = list(_a_droite(page, choisis))
    libelle, cote = None, _COTE
    if valeur is not None:
        possibles = [
            *((x, _COTE) for x in essais),
            *((x, _GAUCHE) for x in a_droite if genre is not GenreChamp.TEXTE),
        ]
        libelle, cote = next(
            (x for x in possibles if _retrouve(pages, genre, *x, (valeur, raison), mots)),
            (None, _COTE),
        )
    return Proposition(
        texte=texte,
        genre=genre,
        valeur=valeur,
        raison=raison,
        libelle=libelle,
        cote=cote,
        voisin=next(iter([*essais, *a_droite]), None),
        mots=mots,
    )


def _sans_libelle(choisis: list[Mot], genre: GenreChamp | None, langue: str | None) -> list[Mot]:
    """Un cadre autour de « Total HT : 10,00 » montre aussi le libellé : seule la valeur reste."""
    for rang, mot in enumerate(choisis[:-1], 1):
        if mot.texte.endswith(":"):
            return choisis[rang:]
    chiffre = next((i for i, m in enumerate(choisis) if any(c.isdigit() for c in m.texte)), 0)
    if not chiffre or any(est_monnaie(m.texte) for m in choisis[:chiffre]):
        return choisis
    reste = choisis[chiffre:]
    trouve = deviner(" ".join(m.texte for m in reste), langue)
    # « Lot 12 rue des Essais » reste entier : la suite n'est ni un nombre ni une date.
    return choisis if trouve is GenreChamp.TEXTE or genre not in (None, trouve) else reste


def _completer(page: Page, mot: Mot, genre: GenreChamp | None) -> list[Mot]:
    ligne = next(x for x in lignes(page) if mot in x.porteurs)
    debut = next(i for i, m in enumerate(ligne.porteurs) if m is mot)
    places: list[tuple[int, int]] = []
    if genre in (None, GenreChamp.DATE):
        depuis = 0
        while place := dates.reperer(ligne.simple, depuis, len(ligne.simple)):
            places.append(place)
            depuis = place[1]
    if genre in (None, GenreChamp.MONTANT):
        places += [t.span() for t in re.finditer(MOTIFS[GenreChamp.MONTANT], ligne.texte)]
    entiers = (ligne.mots(d, f) for d, f in places if d <= debut < f)
    return next(entiers, [mot])


def _a_droite(page: Page, choisis: Sequence[Mot]) -> Iterator[str]:
    ligne = next(x for x in lignes(page) if choisis[-1] in x.porteurs)
    fin = max(i for i, m in enumerate(ligne.porteurs) if m is choisis[-1]) + 1
    suite = next((c for c in ligne.texte[fin:].split("\t") if c.strip()), "")
    yield from (x for x in islice(_fins(suite), 1) if not est_monnaie(x))


def deviner(texte: str, langue: str | None) -> GenreChamp:
    if convertir(_champ(GenreChamp.DATE, []), texte, langue)[0]:
        return GenreChamp.DATE
    montant = isoler(GenreChamp.MONTANT, texte)
    forme = _GROUPES.match(montant) or _DECIMALES.search(montant)
    if forme and convertir(_champ(GenreChamp.MONTANT, []), montant, langue)[0]:
        return GenreChamp.MONTANT
    if _CODE.fullmatch(isoler(GenreChamp.NUMERO, texte)):
        return GenreChamp.NUMERO
    return GenreChamp.TEXTE


def _champ(genre: GenreChamp, libelles: list[str], cote: Cote = _COTE) -> ChampAttendu:
    return ChampAttendu(cle="essai", nom="Essai", genre=genre, libelles=libelles, cote=cote)


def _retrouve(
    pages: Sequence[Page],
    genre: GenreChamp,
    libelle: str,
    cote: Cote,
    voulue: tuple[str, str | None],
    mots: Collection[str],
) -> bool:
    """Le même montant peut être écrit ailleurs : les mots trouvés doivent être ceux choisis.

    Une date ambiguë le reste avec tous les libellés : ce doute ne dit rien du libellé.
    """
    valeur, doute = voulue
    attendu = TypeAttendu(code="essai", nom="Essai", champs=[_champ(genre, [libelle], cote)])
    lu = ExtracteurRegles().extraire(pages, attendu)[0]
    return lu.valeur == valeur and lu.raison in (None, doute) and bool(set(lu.mots) & set(mots))


def _libelles(page: Page, choisis: Sequence[Mot]) -> Iterator[str]:
    """À gauche, puis au-dessus. Le plus long d'abord : il risque moins d'être ailleurs."""
    contenu = lignes(page)
    premier = choisis[0]
    rang, ligne = next((i, x) for i, x in enumerate(contenu) if premier in x.porteurs)
    debut = next(i for i, m in enumerate(ligne.porteurs) if m is premier)
    colle = re.match(r"n[°ºo]\s*(?=\w*\d)", premier.texte, re.I)
    avant = ligne.texte[: debut + (colle.end() if colle else 0)]
    colonnes = [c for c in avant.split("\t") if re.search(r"[^\W\d_]", c)]
    if colonnes:
        yield from _fins(colonnes[-1])
    for dessus in reversed(contenu[max(0, rang - _LIGNES_DESSUS) : rang]):
        if titre := _au_dessus(page, dessus, choisis):
            yield from _fins(titre)
            return


def _fins(texte: str) -> Iterator[str]:
    """« Référence de la facture : » donne aussi « la facture » et « facture »."""
    mots = texte.strip(" \t:=.–—-_*").split()
    propres: list[str] = []
    for mot in reversed(mots):
        # Une valeur voisine change d'un document à l'autre : elle n'est pas un libellé.
        if any(c.isdigit() for c in mot) or len(propres) == _MOTS_MAX:
            break
        propres.insert(0, mot)
    for debut in range(len(propres)):
        fin = " ".join(propres[debut:])
        lettres = [m for m in re.findall(r"[^\W\d_]+", fin) if m.lower() not in _LIAISONS]
        if any(len(m) >= 2 or "°" in fin for m in lettres):
            yield fin


def _au_dessus(page: Page, ligne: Ligne, choisis: Sequence[Mot]) -> str | None:
    gauche, droite = min(m.position[0] for m in choisis), max(m.position[2] for m in choisis)
    debut = 0
    for morceau in ligne.texte.split("\t"):
        mots = ligne.mots(debut, debut + len(morceau))
        debut += len(morceau) + 1
        if mots and mots[0].position[0] < droite and mots[-1].position[2] > gauche:
            return assembler(page.numero, mots, 1.0).texte.replace("\t", " ")
    return None
