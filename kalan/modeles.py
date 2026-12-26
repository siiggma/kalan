"""Objets de résultat. Tout changement de forme augmente VERSION_FORMAT."""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr

from kalan.erreurs import CodeErreur

VERSION_FORMAT: Literal[1] = 1

Fraction = Annotated[float, Field(ge=0, le=1)]
Position = tuple[Fraction, Fraction, Fraction, Fraction]
"""Gauche, haut, droite, bas, en fraction de la page redressée."""


class _Objet(BaseModel):
    model_config = ConfigDict(extra="forbid")


Vertical = Literal["monte", "descend"]


class Mot(_Objet):
    id: str
    texte: str
    position: Position
    score: Fraction | None
    """Vide quand le texte était déjà dans le fichier : aucun OCR n'a été fait."""
    manuscrit: bool | None = None
    """Vide tant que rien ne sait distinguer le manuscrit de l'imprimé."""
    vertical: Vertical | None = None
    """Sens de lecture d'un texte couché dans une page droite. Vide : texte normal."""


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


class Case(_Objet):
    """Case à cocher dessinée sur la page."""

    cochee: bool | None
    """Vide quand l'encre à l'intérieur ne permet pas de décider."""
    position: Position


class _Calculs:
    """Garde ce qui a déjà été calculé sur les mots d'une page, tant qu'ils ne changent pas."""

    def __init__(self) -> None:
        self._mots: tuple[Mot, ...] = ()
        self._faits: dict[Any, Any] = {}

    def __eq__(self, autre: object) -> bool:
        # Deux pages égales restent égales, même si l'une a déjà servi.
        return isinstance(autre, _Calculs)

    __hash__ = None  # type: ignore[assignment]

    def __reduce__(self) -> tuple[Any, ...]:
        return _Calculs, ()

    def lire[T](self, mots: list[Mot], cle: object, calcul: Callable[[], T]) -> T:
        if len(mots) != len(self._mots) or any(
            a is not b for a, b in zip(mots, self._mots, strict=True)
        ):
            self._mots, self._faits = tuple(mots), {}
        faits = self._faits
        if cle not in faits:
            faits[cle] = calcul()
        trouve: T = faits[cle]
        return trouve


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
    dessins_lus: bool = False
    """Faux si l'image n'a pas été regardée : l'absence d'une signature ne dit alors rien."""
    cases: list[Case] = []
    encres: list[Position] = []
    """Dessins à la main, tampons et images : l'encre qui n'est ni du texte, ni un trait, ni une
    case."""
    _calculs: _Calculs = PrivateAttr(default_factory=_Calculs)

    def garder[T](self, cle: object, calcul: Callable[[], T]) -> T:
        """Le résultat de ce calcul, refait seulement si les mots ont changé."""
        return self._calculs.lire(self.mots, cle, calcul)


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
    page: int | None = None
    """Pour une colonne réglée : un tableau peut continuer sur une autre page."""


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
    if avant.vertical != apres.vertical:
        return False
    if avant.vertical:
        milieu = (apres.position[0] + apres.position[2]) / 2
        suit = apres.position[1] - avant.position[1]
        dedans = avant.position[0] <= milieu <= avant.position[2]
        return dedans and (suit <= 0 if avant.vertical == "monte" else suit >= 0)
    milieu = (apres.position[1] + apres.position[3]) / 2
    return avant.position[1] <= milieu <= avant.position[3] and (
        apres.position[0] >= avant.position[0]
    )
