"""Types de documents attendus : comment les reconnaître, quoi y lire et quoi contrôler."""

from datetime import date
from decimal import Decimal
from typing import Annotated, Literal, Self

import regex
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    StringConstraints,
    model_validator,
)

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


Millimetres = Annotated[float, Field(ge=0, le=1000)]
Exactitude = Literal["exacte", "normale", "large"]
"""Erreurs de lecture permises dans un libellé ou un repère."""
Choix = Literal["aucun", "premiere", "derniere", "plus_grande", "proche"]
"""Réponse gardée s'il y en a plusieurs. « aucun » : c'est un doute. « proche » : du repère."""


SorteRepere = Literal["texte", "champ", "trait", "blanc", "code_barres"]


class Repere(_Partie):
    """Ce qui aide à situer la valeur sans être son libellé : un texte imprimé, le plus souvent."""

    sorte: SorteRepere = "texte"
    texte: Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)] = ""
    """Vide pour un trait, un espace blanc ou un code-barres."""
    champ: Cle | None = None
    """Autre champ du document : sa valeur sert de repère."""
    nom: Annotated[str, StringConstraints(pattern=r"^([a-z][a-z0-9_]{0,49})?$")] = ""
    """Nom donné au repère dans un script de recherche."""
    sens: Literal["horizontal", "vertical"] = "horizontal"
    """Pour un trait ou un espace blanc."""
    taille: Millimetres = 20
    """Longueur minimale d'un trait, ou épaisseur minimale d'un espace blanc."""
    cote: Literal["droite", "dessous", "gauche", "dessus"] = "dessous"
    """Place de la valeur par rapport au repère."""
    distance: Millimetres | None = None
    """Vide : n'importe où de ce côté."""
    tolerance: Annotated[float, Field(ge=0.5, le=200)] = 5
    """En millimètres. Au-delà, la note baisse ; à deux fois la tolérance, la place est refusée."""
    presence: Literal["obligatoire", "facultatif", "interdit"] = "facultatif"
    """« obligatoire » : une page sans lui est ignorée. « interdit » : une page avec lui l'est."""
    _place: tuple[int, Position] | None = PrivateAttr(default=None)
    """Page et place de l'autre champ, une fois qu'il est lu."""

    @model_validator(mode="after")
    def _complet(self) -> Self:
        if self.sorte == "texte" and not self.texte:
            raise ValueError("Donner le texte du repère")
        if self.sorte == "champ" and self.champ is None:
            raise ValueError("Choisir le champ qui sert de repère")
        return self


class Ancre(_Partie):
    """Repère que suit la zone de recherche."""

    texte: Court
    position: ZoneRecherche
    """Place du repère sur la page où la zone a été tracée."""


class Exclusion(_Partie):
    """Partie de la page où ne rien chercher."""

    zone: ZoneRecherche
    ancre: Ancre | None = None
    """Elle se déplace avec ce repère, et n'existe pas s'il n'est pas imprimé. Vide : fixe."""

    @model_validator(mode="before")
    @classmethod
    def _ancienne_forme(cls, valeur: object) -> object:
        """Les réglages d'avant donnent seulement la zone."""
        return {"zone": valeur} if isinstance(valeur, list | tuple) else valeur


PagesVoulues = Literal["toutes", "premiere", "derniere", "plage"]


class _SurDesPages(_Partie):
    page: PagesVoulues = "toutes"
    page_debut: int = Field(default=1, ge=1, le=10_000)
    page_fin: int | None = Field(default=None, ge=1, le=10_000)
    """Pour une plage, comptée dans le document. Vide : jusqu'à la dernière page."""

    @model_validator(mode="after")
    def _plage_lisible(self) -> Self:
        if self.page_fin is not None and self.page_fin < self.page_debut:
            raise ValueError("La dernière page de la plage est avant la première")
        return self


class _Recherche(_Partie):
    pass


class ParLibelle(_Recherche):
    sorte: Literal["libelle"] = "libelle"
    libelles: list[Court] = Field(min_length=1, max_length=30)
    cote: Cote = "auto"


class ParMotif(_Recherche):
    """Expression régulière, sur toute la page."""

    sorte: Literal["motif"] = "motif"
    motif: Annotated[Motif, Field(min_length=1)]
    mot_entier: bool = True
    casse: bool = False
    """Vrai : une majuscule et une minuscule sont différentes."""


class ParSignes(_Recherche):
    """Suite de signes permis, d'une longueur donnée."""

    sorte: Literal["signes"] = "signes"
    chiffres: bool = True
    majuscules: bool = False
    minuscules: bool = False
    autres: Annotated[str, Field(max_length=20)] = ""
    """Signes permis en plus, comme « -/ »."""
    mini: int = Field(default=4, ge=1, le=100)
    maxi: int = Field(default=20, ge=1, le=100)

    @model_validator(mode="after")
    def _utile(self) -> Self:
        if self.mini > self.maxi:
            raise ValueError("La longueur minimale dépasse la longueur maximale")
        if not (self.chiffres or self.majuscules or self.minuscules or self.autres):
            raise ValueError("Permettre au moins une sorte de signes")
        return self


class ParDate(_Recherche):
    sorte: Literal["date"] = "date"
    ordre: Literal["auto", "jour_mois", "mois_jour"] = "auto"
    du: date | None = None
    au: date | None = None


class ParMontant(_Recherche):
    sorte: Literal["montant"] = "montant"
    devise: Annotated[str, Field(max_length=10)] = ""
    """Imprimée juste avant ou juste après, comme « € » ou « FCFA »."""
    decimales: int | None = Field(default=None, ge=0, le=3)
    mini: Decimal | None = None
    maxi: Decimal | None = None


class ParTelephone(_Recherche):
    sorte: Literal["telephone"] = "telephone"
    indicatif: Annotated[str, Field(pattern=r"^(\+\d{1,4})?$")] = ""
    chiffres: int | None = Field(default=None, ge=4, le=15)
    """Nombre de chiffres, sans l'indicatif."""


class ParParagraphe(_Recherche):
    """Lignes qui se suivent dans la même colonne, comme une adresse."""

    sorte: Literal["paragraphe"] = "paragraphe"
    mini: int = Field(default=2, ge=1, le=50)
    maxi: int = Field(default=8, ge=1, le=50)
    """Nombre de lignes."""
    alignement: Literal["tous", "gauche", "droite", "centre"] = "tous"
    contient: Annotated[str, Field(max_length=200)] = ""
    """Texte imprimé dans le paragraphe."""

    @model_validator(mode="after")
    def _utile(self) -> Self:
        if self.mini > self.maxi:
            raise ValueError("Le nombre minimal de lignes dépasse le nombre maximal")
        return self


class ParCodeBarres(_Recherche):
    sorte: Literal["code_barres"] = "code_barres"
    genre: Literal["tous", "lineaire", "matrice"] = "tous"
    """« lineaire » : des barres. « matrice » : un carré, comme un code QR."""
    sens: Literal["tous", "horizontal", "vertical"] = "tous"
    motif: Motif = ""
    """Forme que le contenu doit respecter, pour choisir entre plusieurs codes."""


class ParCase(_Recherche):
    """Case cochée à côté d'un texte.

    Pour une liste : chaque option a sa case. Pour « oui ou non » : une case près d'un des
    libellés, ou une case pour « Oui » et une autre pour « Non ».
    """

    sorte: Literal["case"] = "case"
    libelles: list[Court] = Field(default=[], max_length=30)
    """Pour « oui ou non » : textes à côté de la case. Vide : les libellés du champ."""
    cote: Literal["auto", "gauche", "droite"] = "auto"
    """Place de la case par rapport à son texte."""


class ParSignature(_Recherche):
    """Une signature, ou un tampon, est présente dans la zone du champ ou près de ses repères."""

    sorte: Literal["signature"] = "signature"
    largeur: Annotated[float, Field(ge=2, le=100)] = 8
    """En millimètres. Un trait de stylo plus petit ne compte pas."""


Element = Annotated[
    ParMotif | ParSignes | ParDate | ParMontant | ParTelephone, Field(discriminator="sorte")
]


class ParGroupe(_Recherche):
    """Éléments imprimés près les uns des autres. Un seul donne la valeur."""

    sorte: Literal["groupe"] = "groupe"
    elements: list[Element] = Field(min_length=2, max_length=6)
    garde: int = Field(default=1, ge=1, le=6)
    """Rang de l'élément qui donne la valeur."""
    distance: Annotated[float, Field(ge=1, le=300)] = 30
    """En millimètres, entre le premier élément et chacun des autres."""
    minimum: int | None = Field(default=None, ge=2, le=6)
    """Nombre d'éléments qui suffisent, avec celui qui donne la valeur. Vide : tous."""

    @model_validator(mode="after")
    def _utile(self) -> Self:
        if self.garde > len(self.elements):
            raise ValueError("L'élément qui donne la valeur n'existe pas dans le groupe")
        if self.minimum is not None and self.minimum > len(self.elements):
            raise ValueError("Le groupe a moins d'éléments que le nombre demandé")
        return self


Recherche = Annotated[
    ParLibelle
    | ParMotif
    | ParSignes
    | ParDate
    | ParMontant
    | ParTelephone
    | ParParagraphe
    | ParCodeBarres
    | ParGroupe
    | ParCase
    | ParSignature,
    Field(discriminator="sorte"),
]


class ChampAttendu(_SurDesPages):
    cle: Cle
    nom: Court
    genre: GenreChamp = GenreChamp.TEXTE
    libelles: list[Court] = Field(default=[], max_length=30)
    """Textes imprimés près de la valeur, en français et en anglais, du plus sûr au moins sûr."""
    cote: Cote = "auto"
    zone: ZoneRecherche | None = None
    """Partie de la page où la valeur se trouve. Vide : toute la page."""
    ancre: Ancre | None = None
    """La zone se déplace avec ce repère. Vide : elle reste fixe dans la page."""
    secours: list[Ancre] = Field(default=[], max_length=5)
    """Repères que la zone suit, dans l'ordre, quand `ancre` n'est pas imprimé."""
    exclusions: list[Exclusion] = Field(default=[], max_length=10)
    """Parties de la page où ne rien chercher."""
    reperes: list[Repere] = Field(default=[], max_length=10)
    recherches: list[Recherche] = Field(default=[], max_length=10)
    """Essayées dans l'ordre, après les libellés, tant qu'aucune réponse n'est sûre."""
    script: Annotated[str, Field(max_length=20_000)] = ""
    """JavaScript facultatif. `preparer` restreint la recherche, `noter` juge chaque réponse."""
    choix: Choix = "aucun"
    exactitude: Exactitude = "normale"
    forme: Motif = ""
    """Expression régulière que la valeur entière doit respecter."""
    options: list[Court] = Field(default=[], max_length=500)
    """Valeurs possibles d'une liste."""
    obligatoire: bool = False
    manuscrit: bool = False
    """Écrit à la main : lu à part, puis toujours vérifié par une personne."""
    seuil: float = Field(default=0.9, ge=0, le=1)

    @property
    def sur_image(self) -> bool:
        """Vrai pour une case ou une signature : le texte de la page ne dit pas la valeur."""
        return any(isinstance(r, ParCase | ParSignature) for r in self.recherches)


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


class CalculLigne(_Regle):
    """Sur chaque ligne d'un tableau, comme quantité × prix = montant."""

    regle: Literal["calcul_ligne"] = "calcul_ligne"
    tableau: Cle
    facteurs: list[Cle] = Field(min_length=2, max_length=5)
    total: Cle
    tolerance: Decimal = Field(default=Decimal("0.01"), ge=0)


class SommeColonne(_Regle):
    """La somme d'une colonne donne un champ du document, comme le total HT."""

    regle: Literal["somme_colonne"] = "somme_colonne"
    tableau: Cle
    colonne: Cle
    total: Cle
    tolerance: Decimal = Field(default=Decimal("0.01"), ge=0)


Regle = Annotated[
    Forme | Plage | Liste | Calcul | Comparaison | Doublon | Script | CalculLigne | SommeColonne,
    Field(discriminator="regle"),
]


class ColonneAttendue(_Partie):
    cle: Cle
    nom: Court
    genre: Literal[GenreChamp.TEXTE, GenreChamp.NUMERO, GenreChamp.MONTANT, GenreChamp.DATE] = (
        GenreChamp.TEXTE
    )
    titres: list[Court] = Field(default=[], max_length=20)
    """Titres possibles de la colonne. Vide : son nom."""
    recherche: Element | None = None
    """Pour un groupe répété, qui n'a pas de titres."""
    obligatoire: bool = False


class TableauAttendu(_SurDesPages):
    cle: Cle
    nom: Court
    lecture: Literal["titres", "groupe"] = "titres"
    """« titres » : une ligne de titres donne les colonnes. « groupe » : les mêmes éléments
    reviennent plusieurs fois, et le premier commence chaque ligne."""
    colonnes: list[ColonneAttendue] = Field(min_length=1, max_length=20)
    fin: list[Court] = Field(default=[], max_length=20)
    """Textes qui terminent le tableau, en plus de « Total » et des mots habituels."""
    maitresse: Cle | None = None
    """Colonne qui ouvre une ligne dès qu'elle est remplie. Vide : Kalan regarde les nombres."""
    exceptions: list[Court] = Field(default=[], max_length=20)
    """Mots qui n'ouvrent jamais une ligne, comme une unité ou une devise."""
    obligatoire: bool = False

    @model_validator(mode="after")
    def _lisible(self) -> Self:
        cles = [c.cle for c in self.colonnes]
        if len(cles) != len(set(cles)):
            raise ValueError("Deux colonnes ont la même clé")
        if self.lecture == "groupe" and self.colonnes[0].recherche is None:
            raise ValueError("Le premier élément d'un groupe répété a besoin d'une recherche")
        if self.maitresse is not None and self.maitresse not in cles:
            raise ValueError("La colonne qui ouvre une ligne n'existe pas dans ce tableau")
        return self

    def colonne(self, cle: str) -> ColonneAttendue | None:
        return next((c for c in self.colonnes if c.cle == cle), None)


class VarianteAttendue(_Partie):
    """Présentation particulière, reconnue par ce qui est imprimé, comme un numéro fiscal."""

    code: Cle
    nom: Court
    reperes: list[Court] = Field(min_length=1, max_length=10)
    """Tous doivent être imprimés."""
    champs: list[ChampAttendu] = Field(default=[], max_length=200)
    """Ils remplacent ceux du type qui ont la même clé."""
    controles: list[Regle] | None = Field(default=None, max_length=100)
    """Contrôles du type une fois la variante appliquée. Vide : ceux du type."""
    tableaux: list[TableauAttendu] = Field(default=[], max_length=10)


class TypeAttendu(_Partie):
    code: Cle
    nom: Court
    titres: list[Court] = Field(default=[], max_length=50)
    """Titres imprimés en haut du document."""
    mots: list[Court] = Field(default=[], max_length=100)
    """Mots ou expressions typiques."""
    interdits: list[Court] = Field(default=[], max_length=50)
    """Textes qui excluent ce type s'ils sont imprimés en haut du document, comme « Avoir »."""
    champs: list[ChampAttendu] = Field(default=[], max_length=200)
    tableaux: list[TableauAttendu] = Field(default=[], max_length=10)
    controles: list[Regle] = Field(default=[], max_length=100)
    variantes: list[VarianteAttendue] = Field(default=[], max_length=100)
    seuil: float = Field(default=0.9, ge=0, le=1)
    toujours_verifier: bool = False
    """Pièce KYC ou document avec du manuscrit : une personne le vérifie toujours."""

    def champ(self, cle: str) -> ChampAttendu | None:
        return next((c for c in self.champs if c.cle == cle), None)

    def tableau(self, cle: str) -> TableauAttendu | None:
        return next((t for t in self.tableaux if t.cle == cle), None)

    @property
    def avec_manuscrit(self) -> bool:
        return any(c.manuscrit for c in self.champs)
