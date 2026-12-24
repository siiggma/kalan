"""Commandes du terminal : `kalan lire` et `kalan mesurer`."""

import argparse
import io
import json
import platform
import sys
import threading
import time
from pathlib import Path
from typing import Any

import psutil

from kalan.erreurs import ErreurKalan
from kalan.moteur import Kalan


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
    communes.add_argument(
        "--profil", default="auto", choices=["auto", "cpu_8go", "cpu_16go", "gpu"]
    )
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
    return analyseur


def _lire(choix: argparse.Namespace) -> int:
    try:
        document = Kalan(profil=choix.profil).lire(choix.fichier)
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
    moteur = Kalan(profil=choix.profil)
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
        "processeur": _processeur(),
        "coeurs": psutil.cpu_count(),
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


def _processeur() -> str:
    try:
        for ligne in Path("/proc/cpuinfo").read_text(encoding="utf-8").splitlines():
            if ligne.startswith("model name"):
                return ligne.split(":", 1)[1].strip()
    except OSError:
        pass
    return platform.processor() or platform.machine()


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
