"""Enchaîne tous les moteurs, du plus sûr au moins sûr. C'est le seul endroit qui fixe leur ordre.

1. Le type, puis les champs d'après leurs libellés, ou d'après un modèle appris.
2. Les places montrées ou corrigées par une personne, puis le tracé intelligent.
3. Les preuves : le calcul, puis les clés des IBAN et des SIRET.
4. Un modèle libre, seulement pour ce que rien n'a prouvé.
5. Les contrôles, sur les valeurs finales.

Les lignes des tableaux sont rendues à part : elles ne remplissent aucun champ.
"""

import logging
from collections.abc import Callable, Sequence
from dataclasses import dataclass

from kalan import analyse
from kalan.appris import ModeleAppris
from kalan.controle.regles import Contexte, prouves
from kalan.extraction import (
    calcul,
    cles,
    libre,
    lignes_reglees,
    memoire,
    mentions,
    reperes,
    tableau,
)
from kalan.extraction.juge import rejuger
from kalan.extraction.libre import LecteurLibre
from kalan.extraction.memoire import Exemple
from kalan.modeles import Document
from kalan.types import TypeAttendu

_technique = logging.getLogger(__name__)
_PREUVES = (calcul.NOM, cles.NOM, memoire.NOM, mentions.NOM, "placement")


@dataclass(frozen=True)
class Aides:
    """Ce qui complète les libellés. Tout est facultatif."""

    modele: ModeleAppris | None = None
    exemples: Callable[[str], Sequence[Exemple]] = lambda _: ()
    """Documents déjà corrigés, d'après le code du type."""
    libre: LecteurLibre | None = None
    """Trouve un champ d'après son nom, sans libellé."""


def analyser(
    document: Document,
    types: Sequence[TypeAttendu],
    type_impose: str | None = None,
    contexte: Contexte | None = None,
    aides: Aides | None = None,
) -> Document:
    """Reconnaît le type, extrait les champs et les contrôle."""
    lu = extraire(document, types, type_impose, aides)
    attendu = analyse.retenu(types, lu)
    return analyse.appliquer_controles(lu, attendu, contexte) if attendu else lu


def extraire(
    document: Document,
    types: Sequence[TypeAttendu],
    type_impose: str | None = None,
    aides: Aides | None = None,
) -> Document:
    """Sans les contrôles : l'application les fait plus tard, avec les autres documents."""
    aides = aides or Aides()
    # Les contrôles d'un type servent de preuves plus bas, mais ses scripts ne sont pas lancés ici.
    document = avec_tableaux(document)
    muets = [
        t.model_copy(
            update={
                "controles": [],
                "variantes": [v.model_copy(update={"controles": []}) for v in t.variantes],
            }
        )
        for t in types
    ]
    lu = analyse.analyser(
        document,
        muets,
        type_impose,
        classeur=aides.modele.classeur() if aides.modele else None,
        extracteur=aides.modele.extracteur() if aides.modele else None,
    )
    attendu = analyse.retenu(types, lu)
    if attendu is None:
        return lu
    if attendu.tableaux:
        # Un tableau réglé passe avant celui que Kalan a trouvé seul sur la même page.
        regles = lignes_reglees.chercher(lu.pages, attendu.tableaux)
        lu = lu.model_copy(update={"tableaux": [*regles, *lu.tableaux]})
    # « Valeur obligatoire » serait périmé dès que la suite trouve la valeur.
    lu = lu.model_copy(update={"controles": []})
    # Une case ou une signature se lit sur l'image : aucun texte ne peut la remplacer.
    attendu = attendu.model_copy(update={"champs": [c for c in attendu.champs if not c.sur_image]})
    exemples = aides.exemples(attendu.code)
    if lu.type and lu.type.variante:
        # Les documents de la même présentation passent en premier.
        exemples = [*aides.exemples(lu.type.variante), *exemples]
    attendu = _avec_places(lu, attendu)
    lu = memoire.completer(lu, attendu, exemples)
    if exemples:
        # Ce calcul a ses propres bibliothèques : il n'est chargé que s'il sert.
        from kalan import placement

        lu = placement.completer(lu, attendu, exemples)
    lu = calcul.completer(lu, attendu)
    lu = cles.completer(lu, attendu)
    lu = mentions.completer(lu, attendu)
    if aides.libre:
        lu = _avec_libre(lu, attendu, aides.libre)
    if any(c.script for c in attendu.champs):
        lu = lu.model_copy(update={"champs": rejuger(lu.pages, attendu, lu.champs)})
    return lu


def _avec_places(lu: Document, attendu: TypeAttendu) -> TypeAttendu:
    """Les repères qui sont d'autres champs prennent la place trouvée par leur libellé."""
    if not any(r.champ for c in attendu.champs for r in c.reperes):
        return attendu
    mots = {m.id: (p.numero, m) for p in lu.pages for m in p.mots}
    places = {
        c.cle: (ici[0][0], reperes.boite([m for _, m in ici]))
        for c in lu.champs
        if c.valeur and (ici := [mots[id_] for id_ in c.mots if id_ in mots])
    }
    champs = [reperes.resoudre(c, places) for c in attendu.champs]
    return attendu.model_copy(update={"champs": champs})


def avec_tableaux(document: Document) -> Document:
    return document.model_copy(update={"tableaux": tableau.chercher(document.pages)})


def _avec_libre(lu: Document, attendu: TypeAttendu, lecteur: LecteurLibre) -> Document:
    surs = {c.cle: c.valeur for c in lu.champs if c.valeur and c.raison is None}
    # Un calcul juste ou deux corrections valent mieux que l'avis du modèle.
    confirmes = {c.cle for c in lu.champs if c.cle in surs and c.modele in _PREUVES}
    confirmes |= prouves(attendu, surs) | cles.prouves(attendu, surs)
    try:
        return libre.completer(lu, attendu, lecteur, confirmes)
    except Exception as erreur:
        # Cette aide est facultative : son échec ne bloque pas le document. Le message peut
        # contenir une donnée du document : seul son genre est noté.
        _technique.error("%s a échoué (%s)", lecteur.nom, type(erreur).__name__)
        return lu
