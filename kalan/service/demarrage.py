"""Démarre le service : réglages, écoute et journal."""

import ipaddress
import json
import logging
import sqlite3
import sys
from pathlib import Path

import uvicorn

from kalan import profils
from kalan.contrat import Machine
from kalan.lecture.formats import Limites
from kalan.service.api import Service, creer
from kalan.service.coffre import Coffre, ecrire_prive
from kalan.service.equipe import Reglages
from kalan.service.modeles import dossier as dossier_des_modeles
from kalan.service.ouvrier import Manuscrit, Outils, Second
from kalan.service.suivi import Suivi

ADRESSE, PORT = "127.0.0.1", 8460
CALIBRAGE = "calibrage.json"


class ReglageRefuse(Exception):
    """Le service ne démarre pas avec ce réglage."""


def preparer(
    dossier: Path,
    profil: str = "auto",
    lecteurs: int | None = None,
    coeurs: int | None = None,
    gliner: Path | None = None,
    manuscrit: Manuscrit | None = None,
    second: Second | None = None,
    limites: Limites | None = None,
    duree_max: float = 900,
) -> Service:
    dossier.mkdir(parents=True, exist_ok=True, mode=0o700)
    dossier = dossier.resolve()
    if gliner and not gliner.is_dir():
        raise ReglageRefuse("Le dossier de GLiNER n'existe pas")
    if manuscrit:
        fichiers = (manuscrit.programme, manuscrit.modele, manuscrit.vision)
        if not all(f.is_file() for f in fichiers):
            raise ReglageRefuse("Il manque un fichier pour lire le manuscrit")
    if second and not (second.programme.is_file() and second.modele.is_file()):
        raise ReglageRefuse("Il manque un fichier pour le second lecteur")
    try:
        parts = profils.repartir(profil, dossier / CALIBRAGE, lecteurs, coeurs)
    except ValueError as erreur:
        raise ReglageRefuse(str(erreur)) from None
    outils = Outils(
        profil=parts.profil,
        limites=limites or Limites(),
        gliner=gliner.resolve() if gliner else None,
        modeles=dossier_des_modeles(dossier),
        manuscrit=manuscrit,
        second=second,
    )
    return Service(
        dossier=dossier,
        reglages=Reglages(outils, parts.lecteurs, duree_max),
        machine=Machine(
            profil=parts.profil.nom,
            choix=parts.choix,
            moteur=parts.profil.moteur,
            lecteurs=parts.lecteurs,
            coeurs_par_lecteur=parts.profil.budget,
        ),
    )


def servir(
    service: Service,
    adresse: str = ADRESSE,
    port: int = PORT,
    certificat: Path | None = None,
    cle_privee: Path | None = None,
    reseau_prive: bool = False,
) -> None:
    """`reseau_prive` : seuls des conteneurs de cette machine atteignent le service."""
    if not (_locale(adresse) or reseau_prive or (certificat and cle_privee)):
        raise ReglageRefuse("Une écoute sur le réseau demande un certificat et sa clé privée")
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout
    )
    verrou = _seul(service.dossier)
    try:
        uvicorn.run(
            creer(service),
            host=adresse,
            port=port,
            # Les adresses contiennent des numéros choisis par l'application.
            access_log=False,
            log_config=None,
            server_header=False,
            ssl_certfile=certificat,
            ssl_keyfile=cle_privee,
            timeout_graceful_shutdown=10,
        )
    finally:
        verrou.close()


def creer_cle(
    dossier: Path, nom: str, fichier: Path | None, adresse: str, reseau_prive: bool = False
) -> str:
    """`fichier` : fichier de connexion à écrire, pour une application de cette machine."""
    dossier.mkdir(parents=True, exist_ok=True, mode=0o700)
    if fichier and fichier.exists():
        raise ReglageRefuse(f"{fichier} existe déjà")
    suivi = Suivi(dossier)
    try:
        cle = suivi.ajouter_application(nom)
    except ValueError as erreur:
        raise ReglageRefuse(str(erreur)) from None
    finally:
        suivi.fermer()
    if fichier:
        fichier.parent.mkdir(parents=True, exist_ok=True)
        connexion = {"adresse": adresse, "cle": cle, "reseau_prive": reseau_prive}
        ecrire_prive(fichier, json.dumps(connexion).encode())
    return cle


def retirer_cle(dossier: Path, nom: str) -> None:
    """Efface aussi tout ce que le service garde pour cette application."""
    suivi = Suivi(dossier)
    try:
        effaces = suivi.retirer_application(nom)
    finally:
        suivi.fermer()
    if effaces is None:
        raise ReglageRefuse(f"L'application « {nom} » n'existe pas")
    coffre = Coffre(dossier)
    for id_ in effaces:
        coffre.effacer(id_)


def _seul(dossier: Path) -> sqlite3.Connection:
    """Deux services sur le même dossier se voleraient leurs documents."""
    verrou = sqlite3.connect(dossier / "service.verrou", timeout=0, isolation_level=None)
    try:
        verrou.execute("BEGIN EXCLUSIVE")
    except sqlite3.OperationalError:
        verrou.close()
        raise ReglageRefuse("Kalan Engine tourne déjà avec ce dossier") from None
    return verrou


def _locale(adresse: str) -> bool:
    try:
        return ipaddress.ip_address(adresse).is_loopback
    except ValueError:
        return adresse == "localhost"
