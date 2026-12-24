"""Trouve le type réel d'un fichier par son contenu, jamais par son extension."""

import zipfile
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path

from kalan.erreurs import CodeErreur, ErreurKalan


class Format(StrEnum):
    PDF = "pdf"
    IMAGE = "image"
    WORD = "docx"
    EXCEL = "xlsx"
    WORD_ANCIEN = "doc"
    EXCEL_ANCIEN = "xls"

    @property
    def bureautique(self) -> bool:
        return self not in (Format.PDF, Format.IMAGE)


@dataclass(frozen=True)
class Limites:
    taille: int = 100 * 1024**2
    taille_decompressee: int = 1024**3
    pages: int = 500
    pixels: int = 100_000_000


_SIGNATURES_IMAGE = (
    b"\x89PNG\r\n\x1a\n",
    b"\xff\xd8\xff",
    b"II*\x00",
    b"MM\x00*",
    b"BM",
)
_SIGNATURE_OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def verifier(chemin: Path, limites: Limites) -> Format:
    try:
        taille = chemin.stat().st_size
        if taille > limites.taille:
            raise ErreurKalan(
                CodeErreur.FICHIER_TROP_GRAND,
                f"{taille / 1024**2:.0f} Mo, pour une limite de {limites.taille / 1024**2:.0f} Mo",
            )
        with chemin.open("rb") as fichier:
            debut = fichier.read(1024)
    except OSError as erreur:
        raise ErreurKalan(
            CodeErreur.FICHIER_ENDOMMAGE, f"Fichier impossible à ouvrir : {erreur.strerror}"
        ) from erreur
    if not debut:
        raise ErreurKalan(CodeErreur.FICHIER_ENDOMMAGE, "Fichier vide")
    if b"%PDF-" in debut:
        return Format.PDF
    if debut.startswith(_SIGNATURES_IMAGE) or (debut[:4] == b"RIFF" and debut[8:12] == b"WEBP"):
        return Format.IMAGE
    if debut.startswith(b"PK\x03\x04"):
        return _format_zip(chemin, limites)
    if debut.startswith(_SIGNATURE_OLE):
        return _format_ole(chemin)
    raise ErreurKalan(CodeErreur.FORMAT_REFUSE, "Ni PDF, ni image, ni Word, ni Excel")


def _format_zip(chemin: Path, limites: Limites) -> Format:
    try:
        with zipfile.ZipFile(chemin) as archive:
            if sum(e.file_size for e in archive.infolist()) > limites.taille_decompressee:
                raise ErreurKalan(
                    CodeErreur.FICHIER_TROP_GRAND, "Contenu décompressé au-delà de la limite"
                )
            noms = set(archive.namelist())
    except zipfile.BadZipFile as erreur:
        raise ErreurKalan(CodeErreur.FICHIER_ENDOMMAGE, "Archive illisible") from erreur
    if "word/document.xml" in noms:
        return Format.WORD
    if "xl/workbook.xml" in noms:
        return Format.EXCEL
    raise ErreurKalan(CodeErreur.FORMAT_REFUSE, "Archive qui n'est ni Word, ni Excel")


def _format_ole(chemin: Path) -> Format:
    contenu = chemin.read_bytes()

    def contient(flux: str) -> bool:
        return flux.encode("utf-16-le") in contenu

    # Office range un document récent protégé dans une enveloppe à l'ancien format.
    if contient("EncryptedPackage"):
        raise ErreurKalan(CodeErreur.FICHIER_PROTEGE, "Fichier Office avec mot de passe")
    if contient("WordDocument"):
        return Format.WORD_ANCIEN
    if contient("Workbook"):
        return Format.EXCEL_ANCIEN
    raise ErreurKalan(CodeErreur.FORMAT_REFUSE, "Ancien fichier Office non reconnu")
