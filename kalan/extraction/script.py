"""Script de recherche d'un champ, écrit par une personne quand les réglages ne suffisent pas.

`preparer` restreint l'endroit où chercher, et `noter` juge chaque réponse trouvée. Un script peut
écarter ou baisser une réponse. Il ne peut ni créer une valeur, ni augmenter un score.
"""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from kalan.controle import script
from kalan.modeles import Position
from kalan.types import ZoneRecherche

ECARTEE = "Réponse écartée par le script de recherche"
_JUGEES = 200
"""Réponses données à un script pour une page. Au-delà, le réglage ne sert à rien."""

_Nom = Annotated[str, Field(max_length=50)]


class Preparation(BaseModel):
    """Ce que `preparer` peut répondre. Un champ inconnu est une erreur : il serait ignoré."""

    model_config = ConfigDict(extra="forbid")

    ignorer: bool = False
    """Ne rien chercher sur cette page."""
    sous: _Nom | Position | None = None
    au_dessus: _Nom | Position | None = None
    a_droite: _Nom | Position | None = None
    a_gauche: _Nom | Position | None = None
    zone: ZoneRecherche | None = None


class _Note(BaseModel):
    model_config = ConfigDict(extra="forbid")

    score: Annotated[float, Field(ge=0, le=1)]
    raison: Annotated[str, Field(max_length=300)] | None = None


@dataclass(frozen=True)
class Tache:
    """Un appel : une fonction du script, avec ce qu'elle reçoit."""

    fonction: Literal["preparer", "noter"]
    code: str
    entrees: Sequence[Mapping[str, Any]]


@dataclass(frozen=True)
class Rendu:
    sorties: list[Any] = field(default_factory=list)
    """Une par entrée. Vide si la fonction n'est pas écrite."""
    panne: str | None = None


def executer(taches: Sequence[Tache]) -> list[Rendu]:
    """Un seul processus isolé pour tous les champs du document."""
    if not taches:
        return []
    envoi = [
        {"fonction": t.fonction, "code": t.code, "entrees": list(t.entrees[:_JUGEES])}
        for t in taches
    ]
    lignes = script.lancer({"recherches": envoi}, len(taches)).splitlines()
    return [_lire(lignes[i] if i < len(lignes) else "") for i in range(len(taches))]


def _lire(ligne: str) -> Rendu:
    try:
        brute = json.loads(ligne)
    except ValueError:
        return Rendu(panne="a été arrêté")
    if "erreur" in brute:
        return Rendu(panne=str(brute["erreur"])[:300])
    return Rendu(list(brute["reponse"]))


def preparation(sortie: Any) -> Preparation | None:
    """Vide si le script a mal répondu."""
    try:
        return Preparation.model_validate(sortie or {})
    except ValidationError:
        return None


def note(sortie: Any) -> tuple[float, str | None] | None:
    if sortie is None:
        return 1.0, None
    try:
        lue = _Note.model_validate(sortie)
    except ValidationError:
        return None
    return lue.score, lue.raison


def permise(demande: Preparation, reperes: Mapping[str, Position], place: Position) -> bool:
    """La valeur est du bon côté de ce que le script a désigné."""
    if demande.ignorer:
        return False
    milieu = (place[0] + place[2]) / 2, (place[1] + place[3]) / 2
    if (z := demande.zone) and not (z[0] <= milieu[0] <= z[2] and z[1] <= milieu[1] <= z[3]):
        return False
    for voulu, cote in (
        (demande.sous, "sous"),
        (demande.au_dessus, "au_dessus"),
        (demande.a_droite, "a_droite"),
        (demande.a_gauche, "a_gauche"),
    ):
        ici = reperes.get(voulu) if isinstance(voulu, str) else voulu
        if voulu is None:
            continue
        if ici is None:
            # Le repère désigné n'est pas imprimé : rien ne dit que la valeur est bonne.
            return False
        bon = {
            "sous": milieu[1] > ici[3],
            "au_dessus": milieu[1] < ici[1],
            "a_droite": milieu[0] > ici[2],
            "a_gauche": milieu[0] < ici[0],
        }[cote]
        if not bon:
            return False
    return True


def essayer(code: str) -> str | None:
    """Pourquoi ce script ne peut pas servir. Vide s'il répond bien sur un exemple."""
    exemple = {
        "texte": "100001",
        "valeur": "100001",
        "ligne": "Client 100001",
        "page": 1,
        "position": [0.1, 0.1, 0.2, 0.12],
        "score": 0.9,
        "recherche": 0,
    }
    page = {"numero": 1, "pages": 1, "largeur": 595, "hauteur": 842}
    avant = {"reperes": {}, "page": page, "lignes": []}
    apres = {"reponse": exemple, "reperes": {}, "page": page}
    prets, notes = executer([Tache("preparer", code, [avant]), Tache("noter", code, [apres])])
    if panne := prets.panne or notes.panne:
        return panne
    if not prets.sorties and not notes.sorties:
        return "n'a ni « preparer », ni « noter »"
    if prets.sorties and preparation(prets.sorties[0]) is None:
        return "ne renvoie pas un résultat valable dans « preparer »"
    if notes.sorties and note(notes.sorties[0]) is None:
        return "ne renvoie pas un résultat valable dans « noter »"
    return None
