"""Objets de résultat. Tout changement de forme augmente VERSION_FORMAT."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from kalan.erreurs import CodeErreur

VERSION_FORMAT: Literal[1] = 1

Fraction = Annotated[float, Field(ge=0, le=1)]
Position = tuple[Fraction, Fraction, Fraction, Fraction]
"""Gauche, haut, droite, bas, en fraction de la page redressée."""


class _Objet(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Mot(_Objet):
    id: str
    texte: str
    position: Position
    score: Fraction | None
    """Vide quand le texte était déjà dans le fichier : aucun OCR n'a été fait."""
    manuscrit: bool | None = None
    """Vide tant que rien ne sait distinguer le manuscrit de l'imprimé."""


class ErreurPage(_Objet):
    code: CodeErreur
    message: str


class CodeBarres(_Objet):
    id: str
    texte: str
    sorte: str
    """« EAN13 », « Code128 », « QRCode »…"""
    matrice: bool = False
    """Vrai pour un carré, comme un code QR."""
    vertical: bool = False
    position: Position


class Trait(_Objet):
    sens: Literal["horizontal", "vertical"]
    position: Position


class Page(_Objet):
    numero: int
    largeur: float
    """En points (1/72 de pouce), après redressement."""
    hauteur: float
    langue: str | None = None
    source: Literal["texte", "ocr"] | None = None
    modele: str | None = None
    rotation: float = 0.0
    """Degrés à appliquer à l'original, dans le sens horaire, pour redresser la page."""
    erreur: ErreurPage | None = None
    mots: list[Mot] = []
    codes: list[CodeBarres] = []
    traits: list[Trait] = []


class Colonne(_Objet):
    titre: str
    """Titre imprimé."""
    role: str | None = None
    """« designation », « quantite », « prix_unitaire », « montant »… Vide : titre inconnu."""
    cle: str | None = None
    """Colonne réglée par une personne."""


class Cellule(_Objet):
    texte: str
    position: Position | None = None
    score: Fraction | None = None
    valeur: str | None = None
    """Forme normalisée, pour une colonne réglée."""
    raison: str | None = None


class Tableau(_Objet):
    cle: str | None = None
    """Tableau réglé par une personne. Vide : trouvé d'après ses titres habituels."""
    page: int
    colonnes: list[Colonne]
    lignes: list[list[Cellule]]
    """Une cellule par colonne, vide quand rien n'est imprimé."""


class TypeReconnu(_Objet):
    valeur: str | None
    """Vide quand aucun type ne convient."""
    score: Fraction
    modele: str | None = None
    raison: str | None = None
    variante: str | None = None
    """Présentation particulière reconnue."""


class Champ(_Objet):
    cle: str
    texte_lu: str | None
    valeur: str | None
    """Toujours du texte. Un montant reste ainsi un décimal exact."""
    origine: Literal["recuperation", "manuel", "referentiel", "script"]
    document_source: str | None = None
    mots: list[str] = []
    modele: str | None = None
    score: Fraction | None = None
    raison: str | None = None


class Controle(_Objet):
    champs: list[str]
    gravite: Literal["bloquant", "avertissement"]
    message: str


class Document(_Objet):
    version_format: Literal[1] = VERSION_FORMAT
    document: str
    type: TypeReconnu | None = None
    pages: list[Page] = []
    champs: list[Champ] = []
    tableaux: list[Tableau] = []
    controles: list[Controle] = []
    avertissements: list[str] = []

    def texte(self) -> str:
        """Texte brut, une ligne par ligne lue, une page vide entre deux pages."""
        return "\n\n".join(_texte_page(page) for page in self.pages)


def _texte_page(page: Page) -> str:
    lignes: list[list[Mot]] = []
    for mot in page.mots:
        if lignes and meme_ligne(lignes[-1][-1], mot):
            lignes[-1].append(mot)
        else:
            lignes.append([mot])
    return "\n".join(" ".join(m.texte for m in ligne) for ligne in lignes)


def meme_ligne(avant: Mot, apres: Mot) -> bool:
    milieu = (apres.position[1] + apres.position[3]) / 2
    return avant.position[1] <= milieu <= avant.position[3] and (
        apres.position[0] >= avant.position[0]
    )
