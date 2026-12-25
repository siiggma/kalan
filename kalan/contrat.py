"""Contrat de l'API de Kalan Engine : ce que le service et ses clients échangent.

Un champ ajouté ne change pas la version. Le client ignore ce qu'il ne connaît pas ; le service, au
contraire, refuse une demande qu'il ne comprend pas en entier.
"""

from collections.abc import Mapping
from datetime import datetime
from enum import StrEnum
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from kalan.erreurs import CodeErreur
from kalan.modeles import Document, Page
from kalan.types import Cle, TypeAttendu

VERSION_API = "1.0"
MAXIMUM_TYPES = 200

Jeton = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9_.:-]{1,100}$")]
"""Choisi par l'application. Il apparaît dans les journaux : aucune donnée de client dedans."""
Empreinte = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class Code(StrEnum):
    """Les six codes de Kalan, puis ceux du service."""

    FICHIER_PROTEGE = CodeErreur.FICHIER_PROTEGE.value
    FICHIER_ENDOMMAGE = CodeErreur.FICHIER_ENDOMMAGE.value
    FORMAT_REFUSE = CodeErreur.FORMAT_REFUSE.value
    FICHIER_TROP_GRAND = CodeErreur.FICHIER_TROP_GRAND.value
    PAGE_ILLISIBLE = CodeErreur.PAGE_ILLISIBLE.value
    MODELE_INDISPONIBLE = CodeErreur.MODELE_INDISPONIBLE.value
    CLE_REFUSEE = "CLE_REFUSEE"
    INCONNU = "INCONNU"
    """Absent, ou à une autre application : la réponse ne dit pas lequel."""
    CLE_DEJA_UTILISEE = "CLE_DEJA_UTILISEE"
    PAS_TERMINE = "PAS_TERMINE"
    EFFACE = "EFFACE"
    DEMANDE_INVALIDE = "DEMANDE_INVALIDE"
    FICHIER_INCOMPLET = "FICHIER_INCOMPLET"
    MODELE_INCONNU = "MODELE_INCONNU"
    FILE_PLEINE = "FILE_PLEINE"
    ARRET_EN_COURS = "ARRET_EN_COURS"
    DUREE_DEPASSEE = "DUREE_DEPASSEE"
    ARRETS_REPETES = "ARRETS_REPETES"
    ERREUR_INTERNE = "ERREUR_INTERNE"


STATUTS: Mapping[Code, int] = {
    Code.CLE_REFUSEE: 401,
    Code.INCONNU: 404,
    Code.CLE_DEJA_UTILISEE: 409,
    Code.PAS_TERMINE: 409,
    Code.EFFACE: 410,
    Code.FICHIER_TROP_GRAND: 413,
    Code.FORMAT_REFUSE: 415,
    Code.FILE_PLEINE: 429,
    Code.ERREUR_INTERNE: 500,
    Code.MODELE_INDISPONIBLE: 503,
    Code.ARRET_EN_COURS: 503,
}
"""Les autres codes donnent 422."""

REESSAYABLES = frozenset(
    {
        Code.PAS_TERMINE,
        Code.FICHIER_INCOMPLET,
        Code.FILE_PLEINE,
        Code.MODELE_INDISPONIBLE,
        Code.ARRET_EN_COURS,
    }
)


class _Demande(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _Reponse(BaseModel):
    model_config = ConfigDict(extra="ignore")


class Options(_Demande):
    type_impose: Cle | None = None
    identifiants: list[Cle] = Field(default=[], max_length=20)
    """Champs qui changent d'un document à l'autre. Vide : le fichier contient un seul document."""
    memoire: bool = True
    sans_libelle: bool = True
    second_lecteur: Literal["jamais", "si_doute", "toujours"] = "jamais"
    manuscrit: bool = True
    modele: Empreinte | None = None
    """Modèle appris à utiliser. Vide : les règles seules."""
    images: bool = True
    controles: bool = True
    """Faux : l'application les fait plus tard, avec les valeurs des autres documents."""


class Demande(_Demande):
    cle: Jeton
    """La même clé avec la même demande rend le traitement déjà créé."""
    nom: str = Field(default="", max_length=255)
    taille: int | None = Field(default=None, gt=0)
    lot: Jeton | None = None
    priorite: int = Field(default=0, ge=0, le=9)
    types: list[TypeAttendu] = Field(default=[], max_length=MAXIMUM_TYPES)
    profil: Cle | None = None
    """Types déjà enregistrés, à la place de `types`."""
    options: Options = Options()

    @model_validator(mode="after")
    def _coherente(self) -> Self:
        if self.profil and self.types:
            raise ValueError("Donner les types ou un profil, pas les deux")
        codes = [t.code for t in self.types]
        if len(codes) != len(set(codes)):
            raise ValueError("Deux types ont le même code")
        impose = self.options.type_impose
        if impose and not self.profil and impose not in codes:
            raise ValueError("Le type imposé n'est pas dans la demande")
        return self


class Profil(_Demande):
    """Types enregistrés une fois, pour ne pas les renvoyer avec chaque document."""

    types: list[TypeAttendu] = Field(min_length=1, max_length=MAXIMUM_TYPES)


class Correction(_Demande):
    """Document corrigé par une personne. Il aide les documents de même présentation."""

    type: Cle
    pages: list[Page] = Field(max_length=500)
    places: dict[Cle, list[str]]
    """Mots choisis par la personne, pour chaque champ."""
    lue: dict[Cle, str | None] = {}
    corrigee: dict[Cle, str | None] = {}
    validee_le: datetime
    jeu: Literal["entrainement", "test"] | None = None


class Etat(StrEnum):
    ATTEND_FICHIER = "attend_fichier"
    EN_ATTENTE = "en_attente"
    EN_COURS = "en_cours"
    TERMINE = "termine"
    ECHEC = "echec"
    ANNULE = "annule"

    @property
    def fini(self) -> bool:
        return self in (Etat.TERMINE, Etat.ECHEC, Etat.ANNULE)


class Probleme(_Reponse):
    """Erreur au format `application/problem+json`. Elle ne cite jamais le document."""

    status: int
    code: str
    title: str
    reessayable: bool = False
    correlation: str | None = None


class Traitement(_Reponse):
    id: str
    etat: Etat
    etape: str | None = None
    pages_lues: int = 0
    pages: int | None = None
    """Connu seulement à la fin de la lecture."""
    essai: int = 0
    lot: str | None = None
    cree_le: datetime
    expire_le: datetime | None = None
    """Passé ce moment, le traitement est effacé."""
    erreur: Probleme | None = None


class Lot(_Reponse):
    lot: str
    traitements: list[Traitement]


class Doute(_Reponse):
    message: str
    champ: str | None = None


class Coupure(_Reponse):
    page: int
    raison: str | None = None


class Resultat(_Reponse):
    id: str
    version_api: str = VERSION_API
    version_kalan: str
    document: Document
    doutes: list[Doute] = []
    coupures: list[Coupure] = []
    durees_ms: dict[str, int] = {}


class Capacites(_Reponse):
    version_api: str = VERSION_API
    version_kalan: str
    version_format: int
    formats: list[str]
    langues: list[str]
    moteurs: list[str]
    """Ceux qui sont installés et utilisables sur ce serveur."""
    second_lecteur: bool = False
    manuscrit: bool = False
    sans_libelle: bool = False
    scores_calibres: bool = False
    """Faux : un score n'est pas une probabilité."""
    limites: dict[str, int]


class Modele(_Reponse):
    empreinte: str
    nom: str


class Machine(_Reponse):
    """Résumé pour le diagnostic. Aucun choix de moteur ne vient de la marque."""

    profil: str
    choix: str
    moteur: str
    lecteurs: int
    coeurs_par_lecteur: int


class EtatService(_Reponse):
    version_kalan: str
    en_attente: int
    en_cours: int
    termines: int
    echecs: int
    plus_ancien_secondes: int | None = None
    lecteurs_actifs: int
    memoire_mo: int
    machine: Machine
    durees_ms: dict[str, int] = {}
    """Temps moyen par étape, depuis le démarrage."""


class ErreurService(Exception):
    """Refus du service, le même pour lui et pour son client."""

    def __init__(self, code: str, titre: str, correlation: str | None = None) -> None:
        super().__init__(f"{code}: {titre}")
        self.code, self.titre, self.correlation = code, titre, correlation

    @property
    def reessayable(self) -> bool:
        return self.code in REESSAYABLES

    def probleme(self, correlation: str | None = None) -> Probleme:
        connu = Code(self.code) if self.code in Code else Code.ERREUR_INTERNE
        return Probleme(
            status=STATUTS.get(connu, 422),
            code=self.code,
            title=self.titre,
            reessayable=self.reessayable,
            correlation=correlation or self.correlation,
        )


def en_json(objet: BaseModel) -> dict[str, Any]:
    return objet.model_dump(mode="json", exclude_none=True)
