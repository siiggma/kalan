"""Variante d'un type : une présentation particulière, reconnue par ce qui est imprimé."""

from collections.abc import Sequence

from kalan.modeles import Page
from kalan.texte import lignes, occurrences, simplifier
from kalan.types import TypeAttendu, VarianteAttendue

PLUSIEURS = "Plusieurs variantes correspondent à ce document : les réglages généraux sont utilisés"


def choisir(
    pages: Sequence[Page], attendu: TypeAttendu
) -> tuple[VarianteAttendue | None, str | None]:
    """La variante, ou la raison du doute. En cas de doute, le cas général sert seul."""
    if not attendu.variantes:
        return None, None
    contenu = [ligne.simple for page in pages for ligne in lignes(page)]
    trouvees = [v for v in attendu.variantes if all(_imprime(contenu, r) for r in v.reperes)]
    if len(trouvees) > 1:
        return None, PLUSIEURS
    return (trouvees[0], None) if trouvees else (None, None)


def _imprime(contenu: Sequence[str], repere: str) -> bool:
    voulu = simplifier(repere)
    # Un seul chiffre différent désigne une autre société : un numéro doit être exact.
    exactitude = "exacte" if any(c.isdigit() for c in voulu) else "normale"
    if any(True for ligne in contenu for _ in occurrences(ligne, voulu, exactitude)):
        return True
    serre = "".join(c for c in voulu if c.isalnum())
    if exactitude != "exacte" or len(serre) < 6:
        return False
    # « CI 100 0001 » et « CI1000001 » sont le même numéro.
    return any(serre in "".join(c for c in ligne if c.isalnum()) for ligne in contenu)


def appliquer(attendu: TypeAttendu, variante: VarianteAttendue | None) -> TypeAttendu:
    """Le type, avec les champs de la variante à la place des siens."""
    if variante is None:
        return attendu.model_copy(update={"variantes": []}) if attendu.variantes else attendu
    siens = {c.cle: c for c in variante.champs}
    connus = {c.cle for c in attendu.champs}
    tables = {t.cle: t for t in variante.tableaux}
    connues = {t.cle for t in attendu.tableaux}
    controles = attendu.controles if variante.controles is None else variante.controles
    return attendu.model_copy(
        update={
            "champs": [
                *(siens.get(c.cle, c) for c in attendu.champs),
                *(c for c in variante.champs if c.cle not in connus),
            ],
            "tableaux": [
                *(tables.get(t.cle, t) for t in attendu.tableaux),
                *(t for t in variante.tableaux if t.cle not in connues),
            ],
            "controles": controles,
            "variantes": [],
        }
    )
