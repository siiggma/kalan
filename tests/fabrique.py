"""Fabrique des documents fictifs. Aucune donnée réelle."""

from pathlib import Path

import numpy as np
import reportlab
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from reportlab.lib.pagesizes import A4
from reportlab.lib.utils import ImageReader
from reportlab.pdfgen.canvas import Canvas

POLICE = Path(reportlab.__file__).parent / "fonts" / "Vera.ttf"
LIGNES = [
    "Demande de crédit n° CC00001/1",
    "Numéro client : 100001",
    "Échéance : 05/03/2027 à Abidjan, Côte d'Ivoire",
    "Montant demandé : 1 500 000,00 F CFA",
    "Où êtes-vous né ? À l'hôpital, près du château.",
    "Reçu le 24 décembre 2026 par la banque",
    "Le client certifie que les informations sont exactes.",
    "Cette demande sera étudiée par une agence de la banque.",
]


def scan(lignes: list[str] = LIGNES, taille: int = 34) -> Image.Image:
    """Page A4 à 200 points par pouce, comme un scan propre."""
    image = Image.new("RGB", (1654, 2339), "white")
    dessin = ImageDraw.Draw(image)
    police = ImageFont.truetype(str(POLICE), taille)
    for i, ligne in enumerate(lignes):
        dessin.text((150, 200 + i * 80), ligne, font=police, fill="black")
    return image


def scan_penche(degres: float) -> Image.Image:
    """Penche la page dans le sens horaire, sur fond blanc."""
    return scan().rotate(-degres, expand=True, fillcolor="white", resample=Image.Resampling.BICUBIC)


def scan_ombre() -> Image.Image:
    page = np.asarray(scan()).astype(np.float32)
    ombre = np.linspace(1.0, 0.35, page.shape[1])[None, :, None]
    return Image.fromarray((page * ombre).astype(np.uint8))


def scan_flou(rayon: float) -> Image.Image:
    return scan().filter(ImageFilter.GaussianBlur(rayon))


def pdf(chemin: Path, pages: list[list[str] | Image.Image], **options: object) -> Path:
    """Une page de texte pour une liste, une page scannée pour une image."""
    toile = Canvas(str(chemin), pagesize=A4, **options)
    for page in pages:
        if isinstance(page, Image.Image):
            toile.drawImage(ImageReader(page), 0, 0, *A4)
        else:
            toile.setFont("Helvetica", 12)
            for i, ligne in enumerate(page):
                toile.drawString(72, A4[1] - 72 - i * 20, ligne)
        toile.showPage()
    toile.save()
    return chemin


def ole(chemin: Path, flux: str) -> Path:
    """Juste assez d'un ancien fichier Office pour tester la reconnaissance."""
    signature = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"
    chemin.write_bytes(signature + bytes(1016) + flux.encode("utf-16-le"))
    return chemin
