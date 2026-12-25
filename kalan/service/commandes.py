"""Commandes du service : servir, gérer les clés et poser un modèle."""

import argparse
import sys
from pathlib import Path
from typing import Any

from kalan.profils import PROFILS

_PRIVE = "sans HTTPS, entre deux conteneurs de cette machine seulement"


def ajouter(actions: Any) -> None:
    commun = argparse.ArgumentParser(add_help=False)
    commun.add_argument("--dossier", type=Path, required=True, help="données du service")
    servir = actions.add_parser("servir", parents=[commun], help="démarrer Kalan Engine")
    servir.add_argument("--adresse", default="127.0.0.1")
    servir.add_argument("--port", type=int, default=8460)
    servir.add_argument("--certificat", type=Path, help="pour une écoute sur le réseau")
    servir.add_argument("--cle-privee", type=Path)
    servir.add_argument("--reseau-prive", action="store_true", help=_PRIVE)
    servir.add_argument("--profil", default="auto", choices=PROFILS)
    servir.add_argument("--lecteurs", type=int, help="documents lus en même temps")
    servir.add_argument("--coeurs", type=int, help="cœurs que Kalan peut utiliser en tout")
    servir.add_argument("--duree-max", type=float, default=900, help="secondes par document")
    servir.add_argument("--gliner", type=Path, help="dossier du modèle GLiNER, en option")
    servir.add_argument(
        "--manuscrit",
        type=Path,
        nargs=3,
        metavar=("LLAMA_SERVER", "MODELE", "VISION"),
        help="fichiers de GLM-OCR, en option",
    )
    servir.add_argument(
        "--nuextract",
        type=Path,
        nargs=2,
        metavar=("LLAMA_SERVER", "MODELE"),
        help="second lecteur, en option : 6 Go de mémoire en plus",
    )
    servir.set_defaults(action=_proteger(_servir))
    cle = actions.add_parser("cle", help="clés des applications").add_subparsers(
        required=True, metavar="action"
    )
    creer = cle.add_parser("creer", parents=[commun], help="affiche la clé une seule fois")
    creer.add_argument("nom")
    creer.add_argument("--fichier", type=Path, help="fichier de connexion à écrire")
    creer.add_argument("--adresse", default="http://127.0.0.1:8460")
    creer.add_argument("--reseau-prive", action="store_true", help=_PRIVE)
    creer.set_defaults(action=_proteger(_creer))
    retirer = cle.add_parser("retirer", parents=[commun], help="retire la clé et ses données")
    retirer.add_argument("nom")
    retirer.set_defaults(action=_proteger(_retirer))
    lister = cle.add_parser("lister", parents=[commun])
    lister.set_defaults(action=_proteger(_lister))
    modele = actions.add_parser(
        "modele", parents=[commun], help="poser un modèle appris sur le serveur"
    )
    modele.add_argument("source", type=Path)
    modele.set_defaults(action=_proteger(_modele))


def _proteger(action: Any) -> Any:
    def lancer(choix: argparse.Namespace) -> int:
        try:
            from kalan.service.demarrage import ReglageRefuse
        except ImportError:
            print("Installer d'abord kalan[service]", file=sys.stderr)
            return 1
        try:
            action(choix)
        except ReglageRefuse as erreur:
            print(erreur, file=sys.stderr)
            return 1
        return 0

    return lancer


def _servir(choix: argparse.Namespace) -> None:
    from kalan.service import demarrage
    from kalan.service.ouvrier import Manuscrit, Second

    service = demarrage.preparer(
        choix.dossier,
        choix.profil,
        choix.lecteurs,
        choix.coeurs,
        choix.gliner,
        Manuscrit(*(f.resolve() for f in choix.manuscrit)) if choix.manuscrit else None,
        Second(*(f.resolve() for f in choix.nuextract)) if choix.nuextract else None,
        duree_max=choix.duree_max,
    )
    m = service.machine
    print(
        f"Kalan Engine : {m.lecteurs} lecteur(s), {m.coeurs_par_lecteur} cœur(s) chacun,"
        f" {m.moteur}, réglage « {m.choix} »",
        flush=True,
    )
    demarrage.servir(
        service,
        choix.adresse,
        choix.port,
        choix.certificat,
        choix.cle_privee,
        choix.reseau_prive,
    )


def _creer(choix: argparse.Namespace) -> None:
    from kalan.service import demarrage

    cle = demarrage.creer_cle(
        choix.dossier, choix.nom, choix.fichier, choix.adresse, choix.reseau_prive
    )
    print(f"Clé écrite dans {choix.fichier}" if choix.fichier else cle)


def _retirer(choix: argparse.Namespace) -> None:
    from kalan.service import demarrage

    demarrage.retirer_cle(choix.dossier, choix.nom)
    print("Clé et données effacées")


def _lister(choix: argparse.Namespace) -> None:
    from kalan.service.suivi import Suivi

    suivi = Suivi(choix.dossier)
    for nom in suivi.applications():
        print(nom)
    suivi.fermer()


def _modele(choix: argparse.Namespace) -> None:
    from kalan.appris import ModeleIllisible
    from kalan.service import modeles
    from kalan.service.demarrage import ReglageRefuse

    try:
        pose = modeles.ajouter(choix.dossier, choix.source)
    except (ModeleIllisible, OSError):
        raise ReglageRefuse("Ce dossier ne contient pas un modèle utilisable") from None
    print(f"{pose.nom} : {pose.empreinte}")
