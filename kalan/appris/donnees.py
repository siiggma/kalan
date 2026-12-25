"""Exemples annotés, et étiquettes données à chaque mot.

Un jeu de données est un dossier : `jeu.json`, puis un document par ligne dans trois fichiers.
`entrainement.jsonl` apprend, `validation.jsonl` choisit quand s'arrêter, et `test.jsonl` note.
Le modèle ne voit jamais le test. Sans validation, le dernier passage est gardé.
"""

from collections.abc import Iterator, Sequence
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict

from kalan.modeles import Mot, Page

RIEN = "O"
ENTRAINEMENT, VALIDATION, TEST = "entrainement.jsonl", "validation.jsonl", "test.jsonl"
FICHE = "jeu.json"


class Exemple(BaseModel):
    model_config = ConfigDict(extra="forbid")

    type: str
    pages: list[Page]
    places: dict[str, list[str]] = {}
    """Mots qui portent chaque champ. Un champ absent du document n'y est pas."""
    valeurs: dict[str, str] = {}
    """Bonne réponse de chaque champ, vide quand il est absent du document."""


class Carte(BaseModel):
    """Ce que sait un modèle, et d'où il vient."""

    model_config = ConfigDict(extra="forbid")

    version_format: Literal[1] = 1
    nom: str
    jeu: int
    """Numéro du jeu de données qui l'a entraîné."""
    types: list[str]
    etiquettes: list[str]
    longueur: int = 512
    debut: int
    fin: int
    vide: int
    """Signes spéciaux du découpage : début, fin et remplissage."""

    def connait(self, type_: str, cle: str) -> bool:
        return f"B-{type_}/{cle}" in self.etiquettes


def lire(fichier: Path) -> Iterator[Exemple]:
    with fichier.open(encoding="utf-8") as lignes:
        for ligne in lignes:
            if ligne.strip():
                yield Exemple.model_validate_json(ligne)


def etiqueter(page: Page, exemple: Exemple) -> list[str]:
    """« B » ouvre une valeur, « I » la continue. Le type fait partie de l'étiquette."""
    champ_du_mot = {m: cle for cle, mots in exemple.places.items() for m in mots}
    etiquettes, avant = [], None
    for mot in page.mots:
        cle = champ_du_mot.get(mot.id)
        tete = "I" if cle and cle == avant else "B"
        etiquettes.append(f"{tete}-{exemple.type}/{cle}" if cle else RIEN)
        avant = cle
    return etiquettes


def toutes(exemples: Sequence[Exemple]) -> list[str]:
    champs = sorted({(e.type, cle) for e in exemples for cle in e.places})
    return [RIEN, *(f"{tete}-{t}/{c}" for t, c in champs for tete in "BI")]


def cadre(mot: Mot) -> list[int]:
    """Position en millièmes de page, comme l'attend LiLT."""
    g, h, d, b = (round(1000 * v) for v in mot.position)
    return [g, h, max(g, d), max(h, b)]
