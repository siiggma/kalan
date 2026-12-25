"""IBAN et SIRET : leur clé de contrôle montre une lecture fausse ou coupée.

La clé d'un IBAN laisse passer environ une erreur sur cent. Celle d'un SIRET en laisse passer une
sur dix : elle ne suffit donc pas à choisir un numéro loin de son libellé.
"""

import re
from collections.abc import Callable, Iterator, Mapping, Sequence
from dataclasses import dataclass

from kalan.extraction import memoire
from kalan.extraction.conversion import convertir
from kalan.extraction.zone import permise
from kalan.modeles import Champ, Document, Mot
from kalan.texte import lignes, simplifier
from kalan.types import ChampAttendu, TypeAttendu
from kalan.valeurs import GenreChamp

NOM = "cle"
CLE_FAUSSE = "La clé de contrôle du numéro est fausse : lecture à confirmer"
PLUSIEURS = "Plusieurs numéros justes dans le document : lecture à confirmer"
SANS_LIBELLE = "Numéro trouvé sans libellé, à confirmer"
_SCORE, _DOUTE = 0.95, 0.5

# Longueurs du registre des IBAN, pour l'Europe de l'Ouest et l'Afrique de l'Ouest.
_LONGUEURS = {
    **dict.fromkeys(("BF", "BJ", "CI", "ML", "NE", "SN", "TG"), 28),
    **{"BE": 16, "CH": 21, "DE": 22, "ES": 24, "FR": 27, "GB": 22, "IE": 22},
    **{"IT": 27, "LU": 20, "MC": 27, "NL": 18, "PT": 25},
}
_DEBUT_IBAN = re.compile(rf"(?<![^\W_])(?:{'|'.join(_LONGUEURS)}) ?\d\d(?=[ \dA-Z])")
_SIRET = re.compile(r"(?<![\w.,])\d{3} ?\d{3} ?\d{3} ?\d{5}(?![\w]|[.,]\d)")


@dataclass(frozen=True)
class _Lu:
    valeur: str
    """Sans espace."""
    texte: str
    mots: Sequence[Mot]


@dataclass(frozen=True)
class _Genre:
    juste: Callable[[str], bool]
    chercher: Callable[[str], Iterator[tuple[int, int]]]
    """Places possibles dans une ligne."""
    forte: bool
    """La clé suffit à croire un numéro seul de son genre dans le document."""


def iban_juste(valeur: str) -> bool:
    if len(valeur) != _LONGUEURS.get(valeur[:2]) or not re.fullmatch(
        r"[A-Z]{2}[0-9]{2}[A-Z0-9]+", valeur
    ):
        return False
    if valeur[:2] in ("FR", "MC") and not re.fullmatch(r"\d{10}\w{11}\d{2}", valeur[4:]):
        # La banque et le guichet n'ont que des chiffres : « B » lu pour « 8 » s'y voit.
        return False
    return int("".join(str(int(c, 36)) for c in valeur[4:] + valeur[:4])) % 97 == 1


def siret_juste(valeur: str) -> bool:
    if not re.fullmatch(r"[0-9]{14}", valeur):
        return False
    if valeur.startswith("356000000") and sum(map(int, valeur)) % 5 == 0:
        # La Poste suit une autre règle, car elle a trop d'établissements.
        return True
    doubles = (int(c) * (1 + rang % 2) for rang, c in enumerate(reversed(valeur)))
    return sum(d - 9 if d > 9 else d for d in doubles) % 10 == 0


def completer(document: Document, attendu: TypeAttendu) -> Document:
    champs = list(document.champs)
    for rang, champ in enumerate(champs):
        demande = attendu.champ(champ.cle)
        if demande and (genre := _genre(demande)):
            champs[rang] = _verifier(document, demande, champ, genre)
    return document.model_copy(update={"champs": champs})


def prouves(attendu: TypeAttendu, valeurs: Mapping[str, str]) -> set[str]:
    """Champs dont la clé de contrôle est juste."""
    return {
        champ.cle
        for champ in attendu.champs
        if (genre := _genre(champ)) and genre.juste(_serrer(valeurs.get(champ.cle, "")))
    }


def acceptable(champ: ChampAttendu, valeur: str) -> bool:
    """Faux si ce numéro ne peut pas être celui du champ : sa clé de contrôle est fausse."""
    genre = _genre(champ)
    return genre is None or genre.juste(_serrer(valeur))


def a_une_cle(champ: ChampAttendu) -> bool:
    return _genre(champ) is not None


def _genre(champ: ChampAttendu) -> "_Genre | None":
    """D'après le nom ou les libellés du champ : la personne n'a rien à régler."""
    if champ.manuscrit or champ.genre is not GenreChamp.NUMERO:
        return None
    return next((genre for mot, genre in _GENRES.items() if _parle_de(champ, mot)), None)


def _parle_de(champ: ChampAttendu, mot: str) -> bool:
    return any(
        mot in re.findall(r"[^\W_]+", simplifier(texte))
        for texte in (champ.cle, champ.nom, *champ.libelles)
    )


def _verifier(
    document: Document,
    demande: ChampAttendu,
    champ: Champ,
    genre: _Genre,
) -> Champ:
    connus = {
        lu.valeur: lu
        for lu in _trouver(document, demande, genre)
        if genre.juste(lu.valeur) and convertir(demande, lu.valeur, None)[0]
    }
    lue = _serrer(champ.valeur or "")
    # Le libellé a donné le début du bon numéro, comme « FR76 ».
    suites = [lu for lu in connus.values() if set(champ.mots) & {m.id for m in lu.mots}]
    if genre.juste(lue):
        champ = champ.model_copy(update={"valeur": convertir(demande, lue, None)[0] or lue})
    elif len(suites) == 1:
        champ = _prendre(champ, suites[0], None)
    if genre.juste(champ.valeur or ""):
        # Celui du client est aussi juste que celui du fournisseur. Deux corrections tranchent.
        seul = genre.forte or champ.modele == memoire.NOM or not connus.keys() - {champ.valeur}
        return champ if seul else _douter(champ, PLUSIEURS)
    if len(connus) == 1:
        return _prendre(champ, next(iter(connus.values())), None if genre.forte else SANS_LIBELLE)
    if champ.valeur is None:
        return champ
    return _douter(champ, CLE_FAUSSE)


def _douter(champ: Champ, raison: str) -> Champ:
    return champ.model_copy(
        update={"raison": champ.raison or raison, "score": min(champ.score or 0, _DOUTE)}
    )


def _prendre(champ: Champ, lu: _Lu, raison: str | None) -> Champ:
    score = min([_SCORE, *(m.score for m in lu.mots if m.score is not None)])
    return champ.model_copy(
        update={
            "texte_lu": lu.texte,
            "valeur": lu.valeur,
            "mots": [m.id for m in lu.mots],
            "modele": NOM,
            "score": round(min(score, _DOUTE) if raison else score, 4),
            "raison": raison,
        }
    )


def _trouver(document: Document, demande: ChampAttendu, genre: _Genre) -> Iterator[_Lu]:
    for page in document.pages:
        for ligne in lignes(page):
            for debut, fin in genre.chercher(ligne.texte):
                mots = ligne.mots(debut, fin)
                libre = not any(m.manuscrit for m in mots)
                if libre and permise(document.pages, page, mots, demande):
                    texte = ligne.texte[debut:fin]
                    yield _Lu(_serrer(texte), texte.replace("\t", " "), mots)


def _ibans(texte: str) -> Iterator[tuple[int, int]]:
    """Le pays donne la longueur : la suite de la ligne, comme un BIC, n'est pas prise."""
    for debut in _DEBUT_IBAN.finditer(texte):
        reste, fin = _LONGUEURS[debut[0][:2]], debut.start()
        while reste and fin < len(texte) and (texte[fin].isalnum() or texte[fin].isspace()):
            reste -= texte[fin].isalnum()
            fin += 1
        if not reste and not texte[fin : fin + 1].isalnum():
            yield debut.start(), fin


def _sirets(texte: str) -> Iterator[tuple[int, int]]:
    yield from (lu.span() for lu in _SIRET.finditer(texte))


def _serrer(texte: str) -> str:
    return re.sub(r"\s+", "", texte)


_GENRES = {
    "iban": _Genre(iban_juste, _ibans, forte=True),
    "siret": _Genre(siret_juste, _sirets, forte=False),
}
