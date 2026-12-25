"""Types de documents attendus : comment les reconnaître, quoi y lire et quoi contrôler."""

from decimal import Decimal
from typing import Annotated, Literal

import regex
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

from kalan.modeles import Position
from kalan.valeurs import GenreChamp

Cle = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,49}$")]
Court = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]
Gravite = Literal["bloquant", "avertissement"]
Cote = Literal["auto", "droite", "dessous", "gauche", "dessus"]
"""Place de la valeur par rapport à son libellé. « auto » : à droite, sinon en dessous."""


def _zone_valable(zone: Position) -> Position:
    if zone[0] >= zone[2] or zone[1] >= zone[3]:
        raise ValueError("La zone de recherche est vide")
    return zone


ZoneRecherche = Annotated[Position, AfterValidator(_zone_valable)]


def _motif_valable(motif: str) -> str:
    try:
        regex.compile(motif)
    except regex.error as erreur:
        raise ValueError(f"L'expression est mal écrite : {erreur}") from None
    return motif


Motif = Annotated[str, Field(max_length=200), AfterValidator(_motif_valable)]


class _Partie(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ChampAttendu(_Partie):
    cle: Cle
    nom: Court
    genre: GenreChamp = GenreChamp.TEXTE
    libelles: list[Court] = Field(default=[], max_length=30)
    """Textes imprimés près de la valeur, en français et en anglais, du plus sûr au moins sûr."""
    cote: Cote = "auto"
    page: Literal["toutes", "premiere", "derniere"] = "toutes"
    zone: ZoneRecherche | None = None
    """Partie de la page où la valeur se trouve. Vide : toute la page."""
    forme: Motif = ""
    """Expression régulière que la valeur entière doit respecter."""
    options: list[Court] = Field(default=[], max_length=500)
    """Valeurs possibles d'une liste."""
    obligatoire: bool = False
    manuscrit: bool = False
    """Écrit à la main : lu à part, puis toujours vérifié par une personne."""
    seuil: float = Field(default=0.9, ge=0, le=1)


class _Regle(_Partie):
    gravite: Gravite = "bloquant"
    message: Annotated[str, Field(max_length=300)] = ""
    """Vide : un message est écrit d'après la règle."""


class Forme(_Regle):
    regle: Literal["forme"] = "forme"
    champ: Cle
    motif: Motif


class Plage(_Regle):
    regle: Literal["plage"] = "plage"
    champ: Cle
    mini: str = ""
    maxi: str = ""
    apres: Cle | None = None
    """La valeur doit dépasser celle de cet autre champ."""


class Liste(_Regle):
    regle: Literal["liste"] = "liste"
    champ: Cle
    valeurs: list[Court] = Field(min_length=1, max_length=1000)


class Calcul(_Regle):
    regle: Literal["calcul"] = "calcul"
    plus: list[Cle] = Field(min_length=1, max_length=50)
    moins: list[Cle] = Field(default=[], max_length=50)
    total: Cle
    tolerance: Decimal = Field(default=Decimal(0), ge=0)
    taux: list[Annotated[Decimal, Field(gt=0, lt=100)]] = Field(default=[], max_length=20)
    """Taux possibles, en %, du deuxième montant par rapport au premier, comme la TVA et le HT.
    Kalan peut alors trouver les trois montants sans libellé."""


class Comparaison(_Regle):
    regle: Literal["comparaison"] = "comparaison"
    champ: Cle
    """Même valeur dans tous les documents du dossier."""


class Doublon(_Regle):
    regle: Literal["doublon"] = "doublon"
    champ: Cle


class Script(_Regle):
    regle: Literal["script"] = "script"
    champ: Cle | None = None
    """Champ signalé quand le script refuse. Vide : le document entier."""
    nom: Court
    code: Annotated[str, Field(max_length=20_000)]
    modifiables: list[Cle] = Field(default=[], max_length=50)


Regle = Annotated[
    Forme | Plage | Liste | Calcul | Comparaison | Doublon | Script, Field(discriminator="regle")
]


class TypeAttendu(_Partie):
    code: Cle
    nom: Court
    titres: list[Court] = Field(default=[], max_length=50)
    """Titres imprimés en haut du document."""
    mots: list[Court] = Field(default=[], max_length=100)
    """Mots ou expressions typiques."""
    champs: list[ChampAttendu] = Field(default=[], max_length=200)
    controles: list[Regle] = Field(default=[], max_length=100)
    seuil: float = Field(default=0.9, ge=0, le=1)
    toujours_verifier: bool = False
    """Pièce KYC ou document avec du manuscrit : une personne le vérifie toujours."""

    def champ(self, cle: str) -> ChampAttendu | None:
        return next((c for c in self.champs if c.cle == cle), None)

    @property
    def avec_manuscrit(self) -> bool:
        return any(c.manuscrit for c in self.champs)
