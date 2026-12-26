"""Propose une variante quand plusieurs documents corrigés montrent la même présentation."""

import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass

from kalan.modeles import Page
from kalan.texte import lignes, simplifier

DOCUMENTS_MIN = 3
"""En dessous, une ressemblance peut être un hasard."""
_NUMERO = re.compile(r"\d(?:[ ./-]?\d){5}")
"""Un numéro fiscal ou de registre. Plus court, il peut se répéter par hasard."""
_COUPE = re.compile(r"\t|, | - | • ")
"""Une adresse et un numéro sur la même ligne sont deux textes."""
_EN_TETE, _PIED = 0.3, 0.8
_LETTRES = 6
_TEXTES = 2
"""Sans numéro commun, il faut deux textes."""
_PROCHES = 0.35
"""Part de lignes communes entre deux documents de la même présentation. Choix de départ."""
_LONGUEUR = 200


@dataclass(frozen=True)
class Proposee:
    documents: list[int]
    """Rang de chaque document corrigé du groupe."""
    reperes: list[str]
    """Textes imprimés sur tous ces documents, et sur aucun autre document corrigé."""


def proposer(
    corriges: Sequence[Sequence[Page]], autres: Sequence[Sequence[Page]]
) -> list[Proposee]:
    """`autres` : documents du même type sans correction. Ils montrent ce qui est commun à tous."""
    imprimes = [_textes(pages) for pages in corriges]
    ailleurs = [_textes(pages).keys() for pages in autres]
    ou: dict[str, set[int]] = {}
    for rang, textes in enumerate(imprimes):
        for simple in textes:
            ou.setdefault(simple, set()).add(rang)
    groupes: dict[frozenset[int], list[str]] = {}
    for simple, vus in ou.items():
        partout = len(vus) == len(corriges) and all(simple in textes for textes in ailleurs)
        if len(vus) >= DOCUMENTS_MIN and not partout:
            groupes.setdefault(frozenset(vus), []).append(simple)
    pris: set[int] = set()
    trouvees = []
    for rangs, simples in sorted(groupes.items(), key=lambda g: (-len(g[0]), sorted(g[0]))):
        reperes = _reperes(simples)
        if not reperes or pris & rangs or not _semblables([imprimes[i] for i in sorted(rangs)]):
            continue
        pris |= rangs
        ecrits = imprimes[min(rangs)]
        trouvees.append(Proposee(sorted(rangs), [ecrits[r] for r in reperes]))
    return trouvees


def _textes(pages: Sequence[Page]) -> dict[str, str]:
    """Textes de l'en-tête et du pied de page, simplifiés. Le milieu montre des articles."""
    trouves: dict[str, str] = {}
    for page in pages:
        for ligne in lignes(page):
            haut = next(m.position[1] for m in ligne.porteurs if m)
            if _EN_TETE < haut < _PIED:
                continue
            for morceau in _COUPE.split(ligne.texte):
                simple = simplifier(morceau).strip()
                if sum(c.isalnum() for c in simple) >= _LETTRES and len(simple) <= _LONGUEUR:
                    trouves.setdefault(simple, morceau.strip())
    return trouves


def _reperes(simples: Collection[str]) -> list[str]:
    """Un numéro suffit : deux sociétés n'ont jamais le même. Sinon, deux textes."""
    numeros = [s for s in simples if _NUMERO.search(s)]
    if numeros:
        return [min(numeros, key=lambda s: (len(s), s))]
    textes = [s for s in simples if not any(c.isdigit() for c in s)]
    textes.sort(key=lambda s: (len(s), s))
    return textes[:_TEXTES] if len(textes) >= _TEXTES else []


def _semblables(documents: Sequence[Mapping[str, str]]) -> bool:
    premier = documents[0].keys()
    return all(
        len(premier & autre.keys()) >= _PROCHES * min(len(premier), len(autre))
        for autre in documents[1:]
    )
