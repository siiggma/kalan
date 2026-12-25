"""Ce que la machine sait faire. La marque du processeur sert au diagnostic, jamais au choix."""

import math
import platform
import sys
from contextlib import suppress
from dataclasses import dataclass
from importlib import metadata, util
from pathlib import Path
from typing import Any

import psutil

_GROUPE = Path("/sys/fs/cgroup")
_JEUX = ("sse4_2", "avx", "avx2", "avx512f", "avx512_vnni", "avx_vnni", "amx_int8")
# Numéros de l'API IsProcessorFeaturePresent. Windows ne dit rien des autres jeux.
_JEUX_WINDOWS = {"sse4_2": 38, "avx": 39, "avx2": 40, "avx512f": 41}
_MARQUES = {"GenuineIntel": "Intel", "AuthenticAMD": "AMD"}


@dataclass(frozen=True)
class Machine:
    systeme: str
    version: str
    architecture: str
    marque: str
    processeur: str
    instructions: tuple[str, ...]
    coeurs_logiques: int
    coeurs_physiques: int
    coeurs_permis: int
    memoire_totale: int
    memoire_libre: int
    moteurs: dict[str, str]
    """Moteurs de calcul installés, avec leur version."""


def machine() -> Machine:
    marque, processeur, instructions = _processeur()
    logiques = psutil.cpu_count() or 1
    return Machine(
        systeme=platform.system(),
        version=platform.version() if sys.platform == "win32" else platform.release(),
        architecture=platform.machine(),
        marque=_MARQUES.get(marque, marque or "inconnue"),
        processeur=processeur or platform.processor() or platform.machine(),
        instructions=instructions,
        coeurs_logiques=logiques,
        # Un conteneur ou une machine virtuelle ne donne pas toujours ce nombre.
        coeurs_physiques=psutil.cpu_count(logical=False) or logiques,
        coeurs_permis=coeurs_permis(),
        memoire_totale=memoire_totale(),
        memoire_libre=memoire_libre(),
        moteurs=moteurs(),
    )


def coeurs_permis() -> int:
    """Cœurs que ce processus a le droit d'utiliser : affinité, puis quota du conteneur."""
    permis = psutil.cpu_count() or 1
    # Ni macOS ni certains conteneurs ne donnent l'affinité.
    with suppress(AttributeError, psutil.Error):
        permis = min(permis, len(psutil.Process().cpu_affinity()) or permis)
    quota = _quota()
    return max(1, min(permis, math.ceil(quota))) if quota else permis


def _quota() -> float | None:
    try:
        temps, periode = (_GROUPE / "cpu.max").read_text(encoding="ascii").split()
    except (OSError, ValueError):
        try:
            temps = (_GROUPE / "cpu/cpu.cfs_quota_us").read_text(encoding="ascii").strip()
            periode = (_GROUPE / "cpu/cpu.cfs_period_us").read_text(encoding="ascii").strip()
        except OSError:
            return None
    # « max » ou « -1 » : aucune limite.
    if not (temps.isdigit() and periode.isdigit() and int(periode)):
        return None
    return int(temps) / int(periode)


def memoire_totale() -> int:
    """Mémoire de la machine, ou limite du conteneur si elle est plus basse."""
    total = int(psutil.virtual_memory().total)
    limite = _limite_du_conteneur()
    return min(total, limite) if limite else total


def memoire_libre() -> int:
    libre = int(psutil.virtual_memory().available)
    limite = _limite_du_conteneur()
    if not limite:
        return libre
    try:
        prise = int((_GROUPE / "memory.current").read_text(encoding="ascii"))
    except (OSError, ValueError):
        return min(libre, limite)
    return max(0, min(libre, limite - prise))


def _limite_du_conteneur() -> int | None:
    for nom in ("memory.max", "memory/memory.limit_in_bytes"):
        try:
            limite = (_GROUPE / nom).read_text(encoding="ascii").strip()
        except OSError:
            continue
        if limite.isdigit():
            return int(limite)
    return None


def moteurs() -> dict[str, str]:
    """Présents sur le disque. Seul un essai dit s'ils marchent : voir le calibrage."""
    return {
        nom: metadata.version(nom)
        for nom in ("openvino", "onnxruntime")
        if util.find_spec(nom) is not None
    }


def _processeur() -> tuple[str, str, tuple[str, ...]]:
    """Marque, modèle et jeux d'instructions utiles au calcul."""
    if sys.platform == "win32":
        return _processeur_windows()
    try:
        texte = Path("/proc/cpuinfo").read_text(encoding="utf-8")
    except OSError:
        return "", "", ()
    lus: dict[str, str] = {}
    for ligne in texte.splitlines():
        cle, _, valeur = ligne.partition(":")
        lus.setdefault(cle.strip(), valeur.strip())
    drapeaux = set(lus.get("flags", "").split())
    jeux = tuple(j for j in _JEUX if j in drapeaux)
    return lus.get("vendor_id", ""), lus.get("model name", ""), jeux


def _processeur_windows() -> tuple[str, str, tuple[str, ...]]:
    import ctypes
    import winreg

    # Ces modules n'existent que sous Windows : leurs types sont inconnus ailleurs.
    registre: Any = winreg
    noyau: Any = getattr(ctypes, "windll").kernel32  # noqa: B009
    chemin = r"HARDWARE\DESCRIPTION\System\CentralProcessor\0"
    try:
        with registre.OpenKey(registre.HKEY_LOCAL_MACHINE, chemin) as cle:
            marque = str(registre.QueryValueEx(cle, "VendorIdentifier")[0]).strip()
            nom = str(registre.QueryValueEx(cle, "ProcessorNameString")[0]).strip()
    except OSError:
        marque = nom = ""
    jeux = tuple(j for j, n in _JEUX_WINDOWS.items() if noyau.IsProcessorFeaturePresent(n))
    return marque, nom, jeux
