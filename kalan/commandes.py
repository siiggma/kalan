"""Commandes du terminal : lire, analyser, mesurer et évaluer."""

import argparse
import io
import json
import sys
import threading
import time
from dataclasses import asdict
from pathlib import Path
from typing import Any

import psutil
from pydantic import TypeAdapter, ValidationError

from kalan import analyse, chaine, evaluation, profils
from kalan.appris import donnees
from kalan.contrat import ErreurService, Options
from kalan.controle import doutes
from kalan.erreurs import ErreurKalan
from kalan.evaluation import Mesure
from kalan.extraction.libre import LecteurLibre, ModeleLibreIllisible
from kalan.moteur import Kalan
from kalan.profils import calibrage, detection
from kalan.service import commandes as service
from kalan.types import TypeAttendu


def principal(arguments: list[str] | None = None) -> int:
    for flux in (sys.stdout, sys.stderr):
        # La console de Windows n'est pas en UTF-8 par défaut.
        if isinstance(flux, io.TextIOWrapper):
            flux.reconfigure(encoding="utf-8")
    choix = _analyseur().parse_args(arguments)
    return int(choix.action(choix))


def _analyseur() -> argparse.ArgumentParser:
    analyseur = argparse.ArgumentParser(prog="kalan", description="Lecture de documents")
    communes = argparse.ArgumentParser(add_help=False)
    communes.add_argument("--profil", default="auto", choices=profils.PROFILS)
    communes.add_argument("--calibrage", type=Path, help="mesures faites par « kalan calibrer »")
    communes.add_argument("--json", action="store_true", help="résultat en JSON")
    actions = analyseur.add_subparsers(required=True, metavar="commande")
    lire = actions.add_parser("lire", parents=[communes], help="lire un fichier")
    lire.add_argument("fichier", type=Path)
    lire.set_defaults(action=_lire)
    mesurer = actions.add_parser(
        "mesurer", parents=[communes], help="temps par page et pic de mémoire"
    )
    mesurer.add_argument("dossier", type=Path)
    mesurer.set_defaults(action=_mesurer)
    connus = argparse.ArgumentParser(add_help=False)
    connus.add_argument("--types", type=Path, required=True, help="types de documents, en JSON")
    connus.add_argument("--gliner", type=Path, help="dossier du modèle GLiNER, en option")
    analyser = actions.add_parser(
        "analyser", parents=[communes, connus], help="lire, classer et extraire"
    )
    analyser.add_argument("fichier", type=Path)
    analyser.add_argument("--type", help="code du type, s'il est déjà connu")
    analyser.set_defaults(action=_analyser)
    evaluer = actions.add_parser(
        "evaluer", parents=[communes, connus], help="champs exacts par type, sur un jeu de test"
    )
    evaluer.add_argument("dossier", type=Path)
    evaluer.add_argument(
        "--connexion", type=Path, help="mesurer un service Kalan Engine, avec ce fichier"
    )
    evaluer.add_argument(
        "--second-lecteur", default="jamais", choices=["jamais", "si_doute", "toujours"]
    )
    evaluer.add_argument("--modele", help="empreinte d'un modèle appris, posé sur le service")
    evaluer.set_defaults(action=_evaluer)
    entrainer = actions.add_parser(
        "entrainer", help="entraîner un modèle sur un jeu de données, hors du serveur"
    )
    entrainer.add_argument("jeu", type=Path, help="dossier exporté par Colibri Document")
    entrainer.add_argument("--depart", type=Path, required=True, help="modèle LiLT déjà téléchargé")
    entrainer.add_argument("--sortie", type=Path, required=True, help="dossier à créer")
    entrainer.add_argument("--nom", required=True)
    entrainer.add_argument("--epoques", type=int, default=10)
    entrainer.set_defaults(action=_entrainer)
    machine = actions.add_parser("machine", help="processeur, mémoire et moteurs de calcul")
    machine.set_defaults(action=_machine)
    calibrer = actions.add_parser("calibrer", help="mesurer la machine avec des pages fictives")
    calibrer.add_argument("--sortie", type=Path, required=True, help="fichier à écrire")
    calibrer.set_defaults(action=_calibrer)
    service.ajouter(actions)
    return analyseur


def _machine(_: argparse.Namespace) -> int:
    print(_json(asdict(detection.machine())))
    return 0


def _calibrer(choix: argparse.Namespace) -> int:
    def dire(mesure: calibrage.Mesure) -> None:
        temps = f"{mesure.secondes_par_page} s par page" if mesure.meme_texte else "écarté"
        print(f"{mesure.moteur}, {mesure.pages_en_parallele} à la fois : {temps}", flush=True)

    try:
        fait = calibrage.calibrer(dire=dire)
        calibrage.ecrire(choix.sortie, fait)
    except (ErreurKalan, OSError) as erreur:
        print(f"Calibrage impossible : {erreur}", file=sys.stderr)
        return 1
    print(f"Choisi : {fait.moteur}, {fait.pages_en_parallele} à la fois")
    return 0


def _types(chemin: Path) -> list[TypeAttendu] | None:
    try:
        return TypeAdapter(list[TypeAttendu]).validate_json(chemin.read_bytes())
    except (OSError, ValidationError) as erreur:
        print(f"Types de documents illisibles : {erreur}", file=sys.stderr)
        return None


def _libre(choix: argparse.Namespace) -> LecteurLibre | None:
    if choix.gliner is None:
        return None
    from kalan.extraction.gliner import Gliner

    return Gliner(choix.gliner)


def _analyser(choix: argparse.Namespace) -> int:
    types = _types(choix.types)
    if types is None:
        return 1
    if choix.type and analyse.trouver(types, choix.type) is None:
        print(f"Le type « {choix.type} » n'existe pas dans {choix.types}", file=sys.stderr)
        return 1
    moteur = Kalan(profil=profils.choisir(choix.profil, choix.calibrage))
    try:
        aides = chaine.Aides(libre=_libre(choix))
        document = moteur.analyser(moteur.lire(choix.fichier), types, choix.type, aides=aides)
    except ErreurKalan as erreur:
        print(f"{erreur.code} : {erreur.message}", file=sys.stderr)
        return 1
    except ModeleLibreIllisible as erreur:
        print(f"GLiNER ne se charge pas ({erreur})", file=sys.stderr)
        return 1
    if choix.json:
        print(document.model_dump_json(indent=2))
        return 0
    code = document.type.valeur if document.type else None
    print(f"Type : {code or 'non reconnu'}")
    for champ in document.champs:
        print(f"{champ.cle} : {champ.valeur or f'vide ({champ.raison})'}")
    for doute in doutes.chercher(document, analyse.retenu(types, document)):
        print(f"À vérifier : {doute.message}")
    return 0


def _evaluer(choix: argparse.Namespace) -> int:
    types = _types(choix.types)
    if types is None:
        return 1
    try:
        if choix.connexion:
            mesures = _evaluer_service(choix, types)
        else:
            moteur = Kalan(profil=profils.choisir(choix.profil, choix.calibrage))
            exemples = ((moteur.lire(f), reponse) for f, reponse in evaluation.jeu(choix.dossier))
            mesures = evaluation.evaluer(exemples, types, libre=_libre(choix))
    except (ErreurKalan, ErreurService, ModeleLibreIllisible, OSError, ValueError) as erreur:
        print(f"Évaluation arrêtée : {erreur}", file=sys.stderr)
        return 1
    if not mesures:
        print("Aucun document avec sa réponse dans ce dossier", file=sys.stderr)
        return 1
    if choix.json:
        print(_json([m.model_dump() for m in mesures]))
        return 0
    for m in mesures:
        print(
            f"{m.type} : {m.documents} document(s), type exact {m.types_exacts},"
            f" champs exacts {m.champs_exacts} sur {m.champs},"
            f" sans intervention {m.sans_intervention},"
            f" erreurs invisibles {m.erreurs_invisibles}"
        )
    return 0


def _evaluer_service(choix: argparse.Namespace, types: list[TypeAttendu]) -> list[Mesure]:
    from kalan.client import KalanEngine

    options = Options(modele=choix.modele, second_lecteur=choix.second_lecteur)
    with KalanEngine.local(choix.connexion) as kalan:
        return evaluation.evaluer_service(kalan, choix.dossier, types, options)


def _dire_passage(epoque: int, erreur: float, validation: float | None) -> None:
    suite = "" if validation is None else f", {validation:.4f} sur la validation"
    print(f"Passage {epoque} : erreur {erreur:.4f}{suite}", flush=True)


def _entrainer(choix: argparse.Namespace) -> int:
    try:
        from kalan.appris.entrainement import Reglages, entrainer
    except ImportError:
        print("Installer d'abord kalan[entrainement]", file=sys.stderr)
        return 1
    if choix.sortie.exists():
        print(f"{choix.sortie} existe déjà", file=sys.stderr)
        return 1
    try:
        exemples = list(donnees.lire(choix.jeu / donnees.ENTRAINEMENT))
        numero = int(json.loads((choix.jeu / donnees.FICHE).read_text(encoding="utf-8"))["numero"])
        temoins = choix.jeu / donnees.VALIDATION
        validation = list(donnees.lire(temoins)) if temoins.is_file() else []
        entrainer(
            exemples,
            choix.depart,
            choix.sortie,
            choix.nom,
            numero,
            Reglages(epoques=choix.epoques),
            _dire_passage,
            validation,
        )
    except (OSError, ValueError, KeyError) as erreur:
        # Une ligne du jeu peut contenir une donnée d'un client : seul le genre est affiché.
        print(f"Entraînement arrêté : {type(erreur).__name__}", file=sys.stderr)
        return 1
    print("Modèle écrit. L'importer dans Colibri Document pour le mesurer.")
    return 0


def _lire(choix: argparse.Namespace) -> int:
    try:
        document = Kalan(profil=profils.choisir(choix.profil, choix.calibrage)).lire(choix.fichier)
    except ErreurKalan as erreur:
        if choix.json:
            print(_json({"erreur": {"code": erreur.code, "message": erreur.message}}))
        else:
            print(f"{erreur.code} : {erreur.message}", file=sys.stderr)
        return 1
    print(document.model_dump_json(indent=2) if choix.json else document.texte())
    return 0


def _mesurer(choix: argparse.Namespace) -> int:
    fichiers = sorted(f for f in choix.dossier.rglob("*") if f.is_file())
    if not fichiers:
        print("Aucun fichier dans ce dossier", file=sys.stderr)
        return 1
    moteur = Kalan(profil=profils.choisir(choix.profil, choix.calibrage))
    lignes: list[dict[str, Any]] = []
    with _PicMemoire() as pic:
        for fichier in fichiers:
            debut = time.perf_counter()
            ligne: dict[str, Any] = {"fichier": str(fichier.relative_to(choix.dossier))}
            try:
                pages = moteur.lire(fichier).pages
                ligne |= {"pages": len(pages), "ocr": sum(p.source == "ocr" for p in pages)}
            except ErreurKalan as erreur:
                ligne |= {"pages": 0, "ocr": 0, "erreur": erreur.code}
            ligne["secondes"] = round(time.perf_counter() - debut, 2)
            lignes.append(ligne)
    resume = {
        "processeur": detection.machine().processeur,
        "coeurs": detection.coeurs_permis(),
        "profil": moteur.profil.nom,
        "moteur": moteur.profil.moteur,
        "pages_en_parallele": moteur.profil.pages_en_parallele,
        "pic_memoire_mo": round(pic.octets / 1024**2),
        "fichiers": lignes,
    }
    if choix.json:
        print(_json(resume))
        return 0
    print(f"{resume['processeur']}, {resume['coeurs']} cœurs, profil {resume['profil']}")
    for ligne in lignes:
        temps = (
            f"{ligne['secondes'] / ligne['pages']:.2f} s par page"
            if ligne["pages"]
            else ligne["erreur"]
        )
        print(f"{ligne['fichier']} : {ligne['pages']} page(s), {ligne['ocr']} avec OCR, {temps}")
    print(f"Pic de mémoire : {resume['pic_memoire_mo']} Mo")
    return 0


def _json(valeur: object) -> str:
    return json.dumps(valeur, ensure_ascii=False, indent=2)


class _PicMemoire:
    """Relève la mémoire de Kalan et de ses sous-processus, comme LibreOffice."""

    def __init__(self) -> None:
        self.octets = 0
        self._fin = threading.Event()
        self._fil = threading.Thread(target=self._surveiller, daemon=True)

    def __enter__(self) -> "_PicMemoire":
        self._fil.start()
        return self

    def __exit__(self, *_: object) -> None:
        self._fin.set()
        self._fil.join()

    def _surveiller(self) -> None:
        moi = psutil.Process()
        while True:
            total = 0
            for processus in [moi, *moi.children(recursive=True)]:
                try:
                    total += processus.memory_info().rss
                except psutil.Error:
                    continue
            self.octets = max(self.octets, total)
            if self._fin.wait(0.05):
                return


if __name__ == "__main__":
    sys.exit(principal())
