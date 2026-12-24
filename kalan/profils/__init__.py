"""Réglages selon la machine. Le GPU est un bonus, jamais une condition."""

from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import psutil

NomProfil = Literal["cpu_8go", "cpu_16go", "gpu"]
_GO = 1024**3
# Une machine vendue avec 16 Go en montre un peu moins au système.
_SEUIL_16_GO = 14 * _GO


@dataclass(frozen=True)
class Profil:
    nom: NomProfil
    pages_en_parallele: int
    moteur: Literal["openvino", "onnxruntime"]
    gpu: bool = False

    @property
    def fils_par_page(self) -> int:
        return max(1, _processeurs() // self.pages_en_parallele)


def choisir(nom: str = "auto") -> Profil:
    if nom == "auto":
        nom = _nom_automatique()
    if nom == "cpu_8go":
        return Profil("cpu_8go", 1, "openvino")
    if nom == "cpu_16go":
        # Avec moins de quatre cœurs par page, lire en parallèle ne fait rien gagner.
        return Profil("cpu_16go", max(1, min(4, _processeurs() // 4)), "openvino")
    if nom == "gpu":
        return Profil("gpu", 1, "onnxruntime", gpu=True)
    raise ValueError(f"Profil inconnu : {nom}")


def _nom_automatique() -> NomProfil:
    if gpu_disponible():
        return "gpu"
    return "cpu_16go" if memoire_totale() >= _SEUIL_16_GO else "cpu_8go"


def gpu_disponible() -> bool:
    import onnxruntime

    return "CUDAExecutionProvider" in onnxruntime.get_available_providers()


def memoire_totale() -> int:
    """Mémoire de la machine, ou limite du conteneur si elle est plus basse."""
    total = int(psutil.virtual_memory().total)
    for chemin in ("/sys/fs/cgroup/memory.max", "/sys/fs/cgroup/memory/memory.limit_in_bytes"):
        try:
            limite = Path(chemin).read_text(encoding="ascii").strip()
        except OSError:
            continue
        if limite.isdigit():
            total = min(total, int(limite))
    return total


def _processeurs() -> int:
    return psutil.cpu_count() or 1
