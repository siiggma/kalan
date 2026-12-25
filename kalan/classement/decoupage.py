"""Trouve où commence chaque document dans un fichier qui en contient plusieurs.

Pour chaque page, trois indices, du plus sûr au moins sûr : la pagination imprimée, le numéro du
document, le titre en haut de page. Un indice seul et faible, ou deux indices contraires, donnent un
doute : une mauvaise coupure mélangerait deux documents.
"""

import re
from collections.abc import Sequence
from dataclasses import dataclass

from kalan.extraction.regles import ExtracteurRegles
from kalan.modeles import Page
from kalan.texte import Ligne, contient, lignes, simplifier
from kalan.types import TypeAttendu

TITRE_SEUL = "Un titre en haut de page, sans numéro ni pagination pour le confirmer"
CONTRAIRES = "La pagination et le numéro du document se contredisent"
_HAUT, _BORD = 0.35, 0.2
# « 1/2 » seul peut être une date ou une quantité : il doit occuper toute une colonne.
_PAGINATION = re.compile(
    r"(?:\bpages?\s*:?\s*(\d{1,3})\s*(?:/|sur|de|of)\s*(\d{1,3})(?![\d/]))"
    r"|(?:(?:^|\t)\s*(\d{1,3})\s*/\s*(\d{1,3})\s*(?=\t|$))"
)


@dataclass(frozen=True)
class Debut:
    page: int
    """Première page du document."""
    raison: str | None = None
    """Pourquoi cette coupure est à confirmer. Vide quand elle est sûre."""


@dataclass(frozen=True)
class _Indices:
    rang: tuple[int, int] | None
    numeros: frozenset[tuple[str, str]]
    titre: bool


def chercher(
    pages: Sequence[Page], types: Sequence[TypeAttendu], identifiants: Sequence[str]
) -> list[Debut]:
    """`identifiants` : clés des champs qui changent d'un document à l'autre, comme le numéro."""
    if not pages:
        return []
    debuts = [Debut(pages[0].numero)]
    avant = _indices(pages[0], types, identifiants)
    connus = avant.numeros
    for page in pages[1:]:
        ici = _indices(page, types, identifiants)
        nouveau, raison = _comparer(avant, connus, ici)
        if nouveau:
            debuts.append(Debut(page.numero, raison))
            connus = ici.numeros
        else:
            connus = connus | ici.numeros
        avant = ici
    return debuts


def _comparer(
    avant: _Indices, connus: frozenset[tuple[str, str]], ici: _Indices
) -> tuple[bool, str | None]:
    pagination = _selon_la_pagination(avant.rang, ici.rang)
    numero = _selon_le_numero(connus, ici.numeros)
    if pagination is not None and numero is not None and pagination != numero:
        return True, CONTRAIRES
    sur = numero if pagination is None else pagination
    if sur is not None:
        return sur, None
    return ici.titre, TITRE_SEUL if ici.titre else None


def _selon_la_pagination(avant: tuple[int, int] | None, ici: tuple[int, int] | None) -> bool | None:
    if ici is None:
        return None
    if ici[0] == 1:
        return True
    # « 3/3 » après « 1/3 » : une page manque, ou le fichier est dans le désordre.
    suite = avant is not None and avant[1] == ici[1] and avant[0] + 1 == ici[0]
    return False if suite else None


def _selon_le_numero(
    connus: frozenset[tuple[str, str]], ici: frozenset[tuple[str, str]]
) -> bool | None:
    memes_champs = {cle for cle, _ in connus} & {cle for cle, _ in ici}
    if not memes_champs:
        return None
    return not (connus & ici)


def _indices(page: Page, types: Sequence[TypeAttendu], identifiants: Sequence[str]) -> _Indices:
    contenu = lignes(page)
    numeros = set()
    for attendu in types:
        # Le début de chaque document n'est pas encore connu : « première page » ne veut rien dire.
        champs = [
            c.model_copy(update={"page": "toutes"}) for c in attendu.champs if c.cle in identifiants
        ]
        reduit = attendu.model_copy(update={"champs": champs})
        for lu in ExtracteurRegles().extraire([page], reduit) if champs else []:
            if lu.valeur and lu.raison is None:
                numeros.add((lu.cle, lu.valeur))
    titres = [simplifier(t) for a in types for t in a.titres]
    en_haut = [x for x in contenu if _place(x) <= _HAUT]
    titre = any(contient(x.simple, t) for x in en_haut for t in titres)
    return _Indices(_pagination(contenu), frozenset(numeros), titre)


def _pagination(contenu: Sequence[Ligne]) -> tuple[int, int] | None:
    trouvees = set()
    for ligne in contenu:
        for lu in _PAGINATION.finditer(ligne.simple):
            au_bord = _place(ligne) <= _BORD or _place(ligne) >= 1 - _BORD
            if not lu[1] and not au_bord:
                continue
            rang, total = (int(lu[1]), int(lu[2])) if lu[1] else (int(lu[3]), int(lu[4]))
            if 1 <= rang <= total:
                trouvees.add((rang, total))
    return trouvees.pop() if len(trouvees) == 1 else None


def _place(ligne: Ligne) -> float:
    mots = ligne.mots(0, len(ligne.texte))
    return mots[0].position[1] if mots else 1.0
