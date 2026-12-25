"""Mesure la machine une fois, pour choisir le moteur de calcul et le partage des cœurs.

Kalan lit quelques pages fictives avec chaque moteur installé. Il garde le réglage le plus rapide,
mais seulement parmi ceux qui lisent exactement le même texte.
"""

import os
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime
from pathlib import Path
from statistics import median

import numpy as np
from PIL import Image as Dessin
from PIL import ImageDraw, ImageFont
from pydantic import BaseModel, ValidationError

from kalan.erreurs import CodeErreur, ErreurKalan
from kalan.ocr import Image, MoteurOcr
from kalan.profils import Moteur, Profil, detection

_VERSION = 1
_PAGES = 4
_PASSAGES = 3
_GAIN = 0.95
"""Un réglage plus compliqué doit être plus rapide d'au moins 5 %."""
_GO = 1024**3
_PAR_PAGE = 1.5 * _GO


class Mesure(BaseModel):
    moteur: Moteur
    pages_en_parallele: int
    secondes_par_page: float | None = None
    meme_texte: bool = False
    raison: str | None = None


class Calibrage(BaseModel):
    version: int = _VERSION
    fait_le: datetime
    signature: dict[str, str | int]
    moteur: Moteur
    pages_en_parallele: int
    mesures: list[Mesure] = []

    def valable(self) -> bool:
        return self.version == _VERSION and self.signature == signature()


def signature() -> dict[str, str | int]:
    """Si l'un de ces éléments change, les mesures ne veulent plus rien dire."""
    ici = detection.machine()
    versions = {f"version_{nom}": version for nom, version in ici.moteurs.items()}
    return {
        "systeme": ici.systeme,
        "processeur": ici.processeur,
        "coeurs_permis": ici.coeurs_permis,
        "memoire_go": round(ici.memoire_totale / _GO),
        **versions,
    }


def lire(chemin: Path) -> Calibrage | None:
    try:
        return Calibrage.model_validate_json(chemin.read_bytes())
    except (OSError, ValidationError):
        return None


def ecrire(chemin: Path, calibrage: Calibrage) -> None:
    provisoire = chemin.with_suffix(".partiel")
    provisoire.write_text(calibrage.model_dump_json(indent=2), encoding="utf-8")
    os.replace(provisoire, chemin)


def calibrer(
    fabrique: Callable[[Profil], MoteurOcr] | None = None,
    pages: Sequence[Image] | None = None,
    dire: Callable[[Mesure], None] = lambda _: None,
) -> Calibrage:
    if fabrique is None:
        from kalan.ocr.ppocr import PpOcr

        fabrique = PpOcr
    images = list(pages or _pages())
    reference: list[list[str]] | None = None
    mesures: list[Mesure] = []
    moteurs: tuple[Moteur, ...] = ("openvino", "onnxruntime")
    for moteur in moteurs:
        if moteur not in detection.moteurs():
            continue
        for parallele in _partages():
            profil = Profil("calibre", parallele, moteur)
            try:
                secondes, textes = _mesurer(fabrique, profil, images)
            except (ErreurKalan, MemoryError, RuntimeError) as erreur:
                mesures.append(
                    Mesure(
                        moteur=moteur, pages_en_parallele=parallele, raison=type(erreur).__name__
                    )
                )
                dire(mesures[-1])
                break
            # Le premier réglage qui marche est celui d'aujourd'hui : une page, OpenVINO.
            reference = reference or textes
            mesures.append(
                Mesure(
                    moteur=moteur,
                    pages_en_parallele=parallele,
                    secondes_par_page=round(secondes, 3),
                    meme_texte=textes == reference,
                )
            )
            dire(mesures[-1])
    choisie = _meilleure(mesures)
    return Calibrage(
        fait_le=datetime.now(UTC),
        signature=signature(),
        moteur=choisie.moteur,
        pages_en_parallele=choisie.pages_en_parallele,
        mesures=mesures,
    )


def _meilleure(mesures: Sequence[Mesure]) -> Mesure:
    retenue: Mesure | None = None
    for mesure in mesures:
        if not mesure.meme_texte or mesure.secondes_par_page is None:
            continue
        if (
            retenue is None
            or retenue.secondes_par_page is None
            or mesure.secondes_par_page < _GAIN * retenue.secondes_par_page
        ):
            retenue = mesure
    if retenue is None:
        raise ErreurKalan(CodeErreur.MODELE_INDISPONIBLE, "Aucun moteur de calcul ne marche ici")
    return retenue


def _partages() -> list[int]:
    coeurs = detection.coeurs_permis()
    place = max(1, int(detection.memoire_libre() // _PAR_PAGE))
    return [n for n in (1, 2, 4, 8) if n == 1 or (n <= place and coeurs // n >= 2)]


def _mesurer(
    fabrique: Callable[[Profil], MoteurOcr], profil: Profil, images: Sequence[Image]
) -> tuple[float, list[list[str]]]:
    lecteurs = [fabrique(profil) for _ in range(profil.pages_en_parallele)]
    for lecteur in lecteurs:
        lecteur.lire(images[0])  # Le premier passage prépare le moteur : il ne compte pas.
    # Assez de pages pour occuper tous les lecteurs jusqu'au bout.
    travaux = list(images) * max(1, -(-2 * len(lecteurs) // len(images)))
    temps = []
    lus: list[list[str]] = []
    with ThreadPoolExecutor(len(lecteurs)) as fils:
        for _ in range(_PASSAGES):
            debut = time.perf_counter()
            parts = [
                fils.submit(lambda o, p: [o.lire(i) for i in p], o, travaux[rang :: len(lecteurs)])
                for rang, o in enumerate(lecteurs)
            ]
            rendus = [part.result() for part in parts]
            temps.append((time.perf_counter() - debut) / len(travaux))
            lus = [
                [m.texte for m in rendus[i % len(lecteurs)][i // len(lecteurs)]]
                for i in range(len(images))
            ]
    return median(temps), lus


def _pages() -> list[Image]:
    """Pages A4 à 200 points par pouce, entièrement inventées."""
    police = ImageFont.load_default(32)
    pages = []
    for numero in range(1, _PAGES + 1):
        page = Dessin.new("RGB", (1654, 2339), "white")
        dessin = ImageDraw.Draw(page)
        lignes = [f"INVOICE No. FA-10000{numero}", "Client number: 100001", "Date: 24/12/2026"]
        lignes += [
            f"Article {i:02}     Quantity {i + numero}     Price {i * 12 + numero}.50"
            for i in range(1, 25)
        ]
        lignes += ["Net amount: 1250.00", "Tax 20%: 250.00", "Total amount: 1500.00"]
        for rang, ligne in enumerate(lignes):
            dessin.text((140, 150 + rang * 68), ligne, font=police, fill="black")
        pages.append(np.asarray(page, dtype=np.uint8)[:, :, ::-1].copy())
    return pages
