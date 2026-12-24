"""À partir des mots choisis sur un document d'exemple, propose un genre et un libellé.

Rien n'est deviné : un libellé n'est proposé que si les règles retrouvent la même valeur avec lui.
"""

import re
from collections.abc import Collection, Iterator, Sequence

from pydantic import BaseModel

from kalan.extraction.conversion import convertir
from kalan.extraction.regles import ExtracteurRegles, isoler
from kalan.modeles import Mot, Page
from kalan.texte import Ligne, assembler, lignes
from kalan.types import ChampAttendu, TypeAttendu
from kalan.valeurs import GenreChamp

_MOTS_MAX = 6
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


def proposer(
    pages: Sequence[Page], mots: Collection[str], genre: GenreChamp | None = None
) -> Proposition | None:
    """`genre` : celui choisi par la personne. Vide si aucun mot n'est connu."""
    page = next((p for p in pages if any(m.id in mots for m in p.mots)), None)
    if page is None:
        return None
    choisis = [m for m in page.mots if m.id in mots]
    brut = " ".join(m.texte for m in choisis)
    genre = genre or deviner(brut, page.langue)
    texte = isoler(genre, brut)
    valeur, raison = convertir(_champ(genre, []), texte, page.langue)
    libelle = None
    if valeur is not None:
        essais = _libelles(page, choisis)
        libelle = next((x for x in essais if _retrouve(pages, genre, x, valeur, mots)), None)
    return Proposition(texte=texte, genre=genre, valeur=valeur, raison=raison, libelle=libelle)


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


def _champ(genre: GenreChamp, libelles: list[str]) -> ChampAttendu:
    return ChampAttendu(cle="essai", nom="Essai", genre=genre, libelles=libelles)


def _retrouve(
    pages: Sequence[Page], genre: GenreChamp, libelle: str, valeur: str, mots: Collection[str]
) -> bool:
    """Le même montant peut être écrit ailleurs : les mots trouvés doivent être ceux choisis."""
    attendu = TypeAttendu(code="essai", nom="Essai", champs=[_champ(genre, [libelle])])
    lu = ExtracteurRegles().extraire(pages, attendu)[0]
    return lu.valeur == valeur and lu.raison is None and bool(set(lu.mots) & set(mots))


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
