"""Modèles appris posés sur le serveur. Ils arrivent par une commande, jamais par l'API."""

import hashlib
import shutil
from pathlib import Path

from kalan import appris
from kalan.appris.donnees import Carte
from kalan.contrat import Modele

_FICHIERS = ("carte.json", "modele.onnx", "mots.json")


def dossier(service: Path) -> Path:
    return service / "modeles"


def ajouter(service: Path, source: Path) -> Modele:
    """Vérifie que le modèle se charge, puis le range sous son empreinte."""
    nom = appris.charger(source).nom
    empreinte = _empreinte(source)
    cible = dossier(service) / empreinte
    if not cible.exists():
        provisoire = cible.with_suffix(".partiel")
        shutil.rmtree(provisoire, ignore_errors=True)
        provisoire.mkdir(parents=True)
        for fichier in _FICHIERS:
            shutil.copyfile(source / fichier, provisoire / fichier)
        provisoire.rename(cible)
    return Modele(empreinte=empreinte, nom=nom)


def lister(service: Path) -> list[Modele]:
    trouves = []
    for carte in sorted(dossier(service).glob("*/carte.json")):
        if len(carte.parent.name) == 64:
            lue = Carte.model_validate_json(carte.read_bytes())
            trouves.append(Modele(empreinte=carte.parent.name, nom=lue.nom))
    return trouves


def existe(service: Path, empreinte: str) -> bool:
    return (dossier(service) / empreinte).is_dir()


def _empreinte(source: Path) -> str:
    somme = hashlib.sha256()
    for fichier in _FICHIERS:
        with (source / fichier).open("rb") as ouvert:
            somme.update(hashlib.file_digest(ouvert, "sha256").digest())
    return somme.hexdigest()
