"""Libellés que les corrections montrent et que le réglage ne connaît pas encore.

Kalan propose, une personne accepte : un libellé ajouté change la lecture de tous les documents.
"""

from collections.abc import Sequence
from dataclasses import dataclass

from kalan.extraction.auto import essayer
from kalan.extraction.memoire import Exemple
from kalan.extraction.proposition import Proposition, proposer
from kalan.texte import simplifier
from kalan.types import ChampAttendu

DOCUMENTS_MIN = 2
"""Un libellé vu une seule fois peut être un hasard."""
_DOCUMENTS_MAX = 30
_ESSAIS_MAX = 10
_LIBELLES_MAX = 30
"""Limite d'un champ, voir `ChampAttendu.libelles`."""


@dataclass(frozen=True)
class LibelleAppris:
    champ: str
    libelle: str
    documents: list[int]
    """Rang des documents corrigés que ce libellé suffit à bien lire."""


def chercher(
    champs: Sequence[ChampAttendu],
    corriges: Sequence[Exemple],
    temoins: Sequence[Exemple] = (),
) -> list[LibelleAppris]:
    """`corriges` : places montrées par une personne. `temoins` : places déjà bien lues.

    Un libellé qui abîme la lecture d'un seul de ces documents n'est pas proposé.
    """
    corriges, temoins = corriges[:_DOCUMENTS_MAX], temoins[:_DOCUMENTS_MAX]
    return [
        appris
        for champ in champs
        if champ.libelles and not champ.manuscrit and not champ.sur_image
        for appris in _pour_un_champ(champ, corriges, temoins)
    ]


def _pour_un_champ(
    champ: ChampAttendu, corriges: Sequence[Exemple], temoins: Sequence[Exemple]
) -> list[LibelleAppris]:
    voulues = [_montree(champ, e) for e in corriges]
    connus = {simplifier(x) for x in champ.libelles}
    essais: dict[str, tuple[str, int]] = {}
    for voulue in voulues:
        if voulue and voulue.libelle and (simple := simplifier(voulue.libelle)) not in connus:
            ecrit, fois = essais.get(simple, (voulue.libelle, 0))
            essais[simple] = ecrit, fois + 1
    frequents = sorted((x for x in essais.values() if x[1] >= DOCUMENTS_MIN), key=lambda x: -x[1])
    lus = [(i, e, v) for i, (e, v) in enumerate(zip(corriges, voulues, strict=True)) if v]
    surs = [(e, v) for e in temoins if (v := _montree(champ, e))]
    trouves = []
    for libelle, _ in frequents[:_ESSAIS_MAX]:
        if len(champ.libelles) >= _LIBELLES_MAX:
            break
        avec = champ.model_copy(update={"libelles": [*champ.libelles, libelle]})
        notes = [(i, essayer(champ, e, v), essayer(avec, e, v)) for i, e, v in lus]
        gagnes = [i for i, avant, apres in notes if avant <= 0 < apres]
        if len(gagnes) < DOCUMENTS_MIN or any(apres < avant for _, avant, apres in notes):
            continue
        if any(essayer(avec, e, v) < essayer(champ, e, v) for e, v in surs):
            continue
        trouves.append(LibelleAppris(champ.cle, libelle, gagnes))
        # Le libellé suivant doit apporter quelque chose de plus.
        champ = avec
    return trouves


def _montree(champ: ChampAttendu, exemple: Exemple) -> Proposition | None:
    places = exemple.places.get(champ.cle)
    return proposer(exemple.pages, places, champ.genre) if places else None
