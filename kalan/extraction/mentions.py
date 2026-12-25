"""Reconnaît l'émetteur d'une facture à ses mentions légales.

« EXEMPLE SARL au capital de 1 000 000 FCFA, RCCM … » : la loi demande cette phrase, et elle parle
toujours de celui qui émet le document. Elle donne donc son nom, même sans le libellé
« Fournisseur », et dit lequel de deux numéros est le sien.
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass

import regex

from kalan.extraction import cles
from kalan.extraction.conversion import DELAI, convertir
from kalan.extraction.regles import MOTIFS, PLUSIEURS, isoler
from kalan.extraction.zone import permise
from kalan.modeles import Champ, Document, Mot, Page
from kalan.texte import Ligne, lignes, simplifier
from kalan.types import ChampAttendu, TypeAttendu
from kalan.valeurs import GenreChamp

NOM = "mentions"
A_CONFIRMER = "Nom lu dans les mentions légales, à confirmer"
_SCORE, _DOUTE = 0.95, 0.5
_MOTS_DU_NOM = 8
_EMETTEURS = {*"fournisseur vendeur emetteur prestataire".split()}
_CAPITAL = re.compile(r"\bau capital (?:social )?de\b")
_COUPURE = re.compile(r"\s*(?:[,;|•\t]|[-–—]\s)")
_FORMES = re.compile(
    r"(?:\b(?:sarlu?|sasu?|sa|eurl|snc|sci|selarl|scop|gie|societe|anonyme|par actions|simplifiee"
    r"|a responsabilite limitee|unipersonnelle)\b[\s.,]*)+"
)


@dataclass(frozen=True)
class _Nom:
    texte: str
    mots: Sequence[Mot]
    repete: bool
    """Aussi écrit ailleurs, comme dans l'en-tête."""


def completer(document: Document, attendu: TypeAttendu) -> Document:
    genres = (GenreChamp.TEXTE, GenreChamp.NUMERO)
    concernes = [
        c
        for c in attendu.champs
        if c.genre in genres and not c.manuscrit and _parle_de_l_emetteur(c)
    ]
    if not concernes:
        return document
    lues = [(page, ligne) for page in document.pages for ligne in lignes(page)]
    legales = [(page, ligne) for page, ligne in lues if _CAPITAL.search(ligne.simple)]
    if not legales:
        return document
    champs = {c.cle: c for c in document.champs}
    for demande in concernes:
        champ = champs.get(demande.cle)
        if champ is None or (champ.valeur and champ.raison is None):
            continue
        if demande.genre is GenreChamp.TEXTE:
            champs[demande.cle] = _nommer(document, demande, champ, legales, lues)
        elif champ.raison == PLUSIEURS and not cles.a_une_cle(demande):
            # Un IBAN ou un SIRET a déjà été contrôlé par sa clé.
            champs[demande.cle] = _departager(document, demande, champ, legales)
    return document.model_copy(update={"champs": [champs[c.cle] for c in document.champs]})


def _parle_de_l_emetteur(champ: ChampAttendu) -> bool:
    textes = " ".join((champ.cle, champ.nom, *champ.libelles))
    return bool(_EMETTEURS & set(re.findall(r"[^\W_]+", simplifier(textes))))


def _nommer(
    document: Document,
    demande: ChampAttendu,
    champ: Champ,
    legales: Sequence[tuple[Page, Ligne]],
    lues: Sequence[tuple[Page, Ligne]],
) -> Champ:
    noms = [
        nom
        for page, ligne in legales
        if (nom := _nom(ligne, lues)) and permise(document.pages, page, nom.mots, demande)
    ]
    if len({simplifier(n.texte) for n in noms}) != 1:
        return champ
    nom = noms[0]
    valeur, raison = convertir(demande, nom.texte, None)
    if valeur is None:
        return champ
    raison = raison or (None if nom.repete else A_CONFIRMER)
    return _prendre(champ, nom.texte, valeur, nom.mots, raison)


def _nom(ligne: Ligne, lues: Sequence[tuple[Page, Ligne]]) -> _Nom | None:
    capital = _CAPITAL.search(ligne.simple)
    assert capital is not None
    fin = capital.start()
    if coupure := _COUPURE.search(ligne.simple, 0, fin):
        fin = coupure.start()
    fin = len(ligne.texte[:fin].rstrip())
    simple = ligne.simple[:fin]
    propre = _FORMES.sub(" ", simple).strip(" .,")
    if not any(c.isalpha() for c in propre) or len(simple.split()) > _MOTS_DU_NOM:
        # « SAS au capital de … » sans le nom : il est sur une autre ligne.
        return None
    mots = ligne.mots(0, fin)
    if not mots or any(m.manuscrit for m in mots):
        return None
    motif = re.compile(rf"(?<!\w){re.escape(simple)}(?!\w)")
    repete = any(
        motif.search(autre.simple) for _, autre in lues if not _CAPITAL.search(autre.simple)
    )
    return _Nom(ligne.texte[:fin], mots, repete)


def _departager(
    document: Document,
    demande: ChampAttendu,
    champ: Champ,
    legales: Sequence[tuple[Page, Ligne]],
) -> Champ:
    """Entre le numéro du client et celui du fournisseur, les mentions légales tranchent."""
    trouves = {
        valeur: (texte, mots)
        for page, ligne in legales
        for texte, valeur, mots in _numeros(ligne, demande)
        if permise(document.pages, page, mots, demande)
    }
    if len(trouves) != 1:
        return champ
    valeur, (texte, mots) = next(iter(trouves.items()))
    return _prendre(champ, texte, valeur, mots, None)


def _numeros(ligne: Ligne, demande: ChampAttendu) -> Iterator[tuple[str, str, Sequence[Mot]]]:
    """Le numéro écrit juste après un libellé du champ, dans la phrase légale."""
    motif = demande.forme or MOTIFS[GenreChamp.NUMERO]
    motif = motif.removeprefix("^").removesuffix("$")
    for libelle in demande.libelles:
        entete = rf"(?<!\w){re.escape(simplifier(libelle))}[\s:.°º]*"
        for lu in re.finditer(entete, ligne.simple):
            try:
                place = regex.match(rf"(?:{motif})(?!\w)", ligne.texte, pos=lu.end(), timeout=DELAI)
            except (TimeoutError, regex.error):
                continue
            if place is None:
                continue
            texte = isoler(GenreChamp.NUMERO, place[0])
            valeur, raison = convertir(demande, texte, None)
            if valeur is not None and raison is None and any(c.isdigit() for c in valeur):
                yield texte, valeur, ligne.mots(*place.span())


def _prendre(
    champ: Champ, texte: str, valeur: str, mots: Sequence[Mot], raison: str | None
) -> Champ:
    score = min([_SCORE, *(m.score for m in mots if m.score is not None)])
    return champ.model_copy(
        update={
            "texte_lu": texte,
            "valeur": valeur,
            "mots": [m.id for m in mots],
            "modele": NOM,
            "score": round(min(score, _DOUTE) if raison else score, 4),
            "raison": raison,
        }
    )
