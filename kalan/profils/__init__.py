"""Réglages selon la machine. Le GPU est un bonus, jamais une condition.

Dans l'ordre : un profil imposé, un calibrage encore valable, le profil d'après la mémoire. Le mode
sûr est le dernier recours, quand OpenVINO ne se charge pas.
"""

from dataclasses import dataclass, replace
from pathlib import Path
from typing import Literal

from kalan.profils import detection

NomProfil = Literal["cpu_8go", "cpu_16go", "gpu", "sur", "calibre"]
Moteur = Literal["openvino", "onnxruntime"]
PROFILS = ("auto", "cpu_8go", "cpu_16go", "gpu", "sur")
_GO = 1024**3
# Une machine vendue avec 16 Go en montre un peu moins au système.
_SEUIL_16_GO = 14 * _GO
_PAR_LECTEUR = 3 * _GO
"""Mesuré : PP-OCRv6 et GLiNER dans un même processus."""
_RESERVE = 2 * _GO
_COEURS_PAR_LECTEUR = 4
"""Mesuré : avec moins, un deuxième lecteur ne fait presque rien gagner."""
_LECTEURS_MAX = 16


@dataclass(frozen=True)
class Profil:
    nom: NomProfil
    pages_en_parallele: int
    moteur: Moteur
    gpu: bool = False
    coeurs: int = 0
    """Budget de cœurs, partagé entre les pages. Zéro : tous ceux qui sont permis."""

    @property
    def budget(self) -> int:
        return self.coeurs or _processeurs()

    @property
    def fils_par_page(self) -> int:
        return max(1, self.budget // self.pages_en_parallele)

    def de_secours(self) -> "Profil | None":
        """Le même, avec l'autre moteur de calcul : plus lent, mais il lit le même texte."""
        return replace(self, moteur="onnxruntime") if self.moteur == "openvino" else None


@dataclass(frozen=True)
class Repartition:
    """Réglages du service : combien de lecteurs, et le profil de chacun."""

    lecteurs: int
    profil: Profil
    choix: Literal["manuel", "calibrage", "profil", "mode sûr"]


def choisir(nom: str = "auto", calibrage: Path | None = None) -> Profil:
    if nom == "auto":
        if calibrage and (trouve := _calibre(calibrage)):
            return trouve
        nom = _nom_automatique()
    if nom == "cpu_8go":
        return Profil("cpu_8go", 1, "openvino")
    if nom == "cpu_16go":
        # Avec moins de quatre cœurs par page, lire en parallèle ne fait rien gagner.
        return Profil("cpu_16go", max(1, min(4, _processeurs() // 4)), "openvino")
    if nom == "gpu":
        return Profil("gpu", 1, "onnxruntime", gpu=True)
    if nom == "sur":
        return Profil("sur", 1, "onnxruntime")
    raise ValueError(f"Profil inconnu : {nom}")


def repartir(
    nom: str = "auto",
    calibrage: Path | None = None,
    lecteurs: int | None = None,
    coeurs: int | None = None,
) -> Repartition:
    """Chaque lecteur lit une page à la fois : beaucoup de documents n'ont qu'une page."""
    if (coeurs is not None and coeurs < 1) or (lecteurs is not None and lecteurs < 1):
        raise ValueError("Il faut au moins un cœur et un lecteur")
    profil = choisir(nom, calibrage)
    permis = min(coeurs or _processeurs(), _processeurs())
    if profil.nom == "sur":
        return Repartition(1, replace(profil, coeurs=permis), "mode sûr")
    choix: Literal["manuel", "calibrage", "profil"] = (
        "manuel" if lecteurs or nom != "auto" else "profil"
    )
    if lecteurs is None:
        if profil.nom == "calibre":
            choix, lecteurs = "calibrage", profil.pages_en_parallele
        elif profil.nom in ("cpu_8go", "gpu"):
            lecteurs = 1
        else:
            lecteurs = permis // _COEURS_PAR_LECTEUR
        lecteurs = min(lecteurs, permis, _selon_la_memoire(), _LECTEURS_MAX)
    lecteurs = max(1, lecteurs)
    chacun = replace(profil, pages_en_parallele=1, coeurs=max(1, permis // lecteurs))
    return Repartition(lecteurs, chacun, choix)


def _selon_la_memoire() -> int:
    return max(1, (memoire_totale() - _RESERVE) // _PAR_LECTEUR)


def _calibre(chemin: Path) -> Profil | None:
    from kalan.profils import calibrage

    garde = calibrage.lire(chemin)
    if garde is None or not garde.valable():
        return None
    return Profil("calibre", garde.pages_en_parallele, garde.moteur)


def _nom_automatique() -> NomProfil:
    if gpu_disponible():
        return "gpu"
    return "cpu_16go" if memoire_totale() >= _SEUIL_16_GO else "cpu_8go"


def gpu_disponible() -> bool:
    import onnxruntime

    return "CUDAExecutionProvider" in onnxruntime.get_available_providers()


def memoire_totale() -> int:
    return detection.memoire_totale()


def _processeurs() -> int:
    return detection.coeurs_permis()
