"""Classement par titres et mots typiques.

Les scores sont des ordres de grandeur choisis à la main. Ils seront ajustés avec le jeu de test.
"""

from collections.abc import Sequence

from kalan.modeles import Page, TypeReconnu
from kalan.texte import Ligne, contient, lignes, simplifier
from kalan.types import TypeAttendu

_TITRE_EN_HAUT, _TITRE_AILLEURS = 0.95, 0.75
_MOTS_MINI, _MOTS_MAXI = 0.4, 0.85
_HAUT_DE_PAGE = 0.35
_ECART = 0.1
INTERDIT = "Un texte interdit par le type est imprimé en haut du document"


class ClasseurRegles:
    nom = "regles"

    def classer(self, pages: Sequence[Page], types: Sequence[TypeAttendu]) -> TypeReconnu:
        lues = [ligne for page in pages for ligne in lignes(page)]
        notes = sorted(((_note(lues, t), t.code) for t in types), reverse=True)
        if not notes or notes[0][0] == 0:
            return TypeReconnu(
                valeur=None, score=0, modele=self.nom, raison="Aucun type ne ressemble au document"
            )
        note, code = notes[0]
        if len(notes) > 1 and note - notes[1][0] < _ECART:
            return TypeReconnu(
                valeur=code, score=0.5, modele=self.nom, raison="Deux types se ressemblent trop"
            )
        return TypeReconnu(valeur=code, score=round(note, 4), modele=self.nom)


def _note(lues: Sequence[Ligne], attendu: TypeAttendu) -> float:
    titres = [simplifier(t) for t in attendu.titres]
    note = 0.0
    for ligne in lues:
        if any(contient(ligne.simple, titre) for titre in titres):
            premier = ligne.mots(0, len(ligne.texte))[:1]
            en_haut = ligne.page == 1 and premier and premier[0].position[1] <= _HAUT_DE_PAGE
            note = max(note, _TITRE_EN_HAUT if en_haut else _TITRE_AILLEURS)
    if attendu.mots:
        trouves = sum(any(contient(x.simple, simplifier(m)) for x in lues) for m in attendu.mots)
        if trouves:
            part = trouves / len(attendu.mots)
            note = max(note, _MOTS_MINI + (_MOTS_MAXI - _MOTS_MINI) * part)
    return note


def interdit(pages: Sequence[Page], attendu: TypeAttendu) -> bool:
    """Un texte qui exclut ce type est imprimé en haut de la première page.

    Plus bas, « avoir » est souvent un verbe ou un autre document cité.
    """
    if not attendu.interdits or not pages:
        return False
    haut = [
        ligne
        for ligne in lignes(pages[0])
        if (mots := ligne.mots(0, len(ligne.texte))) and mots[0].position[1] <= _HAUT_DE_PAGE
    ]
    return any(contient(x.simple, simplifier(t)) for x in haut for t in attendu.interdits)
