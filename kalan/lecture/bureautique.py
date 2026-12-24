"""Convertit Word et Excel en PDF avec LibreOffice, pour obtenir pages et positions."""

import os
import shutil
import subprocess
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

from kalan.erreurs import CodeErreur, ErreurKalan
from kalan.lecture import classeur
from kalan.lecture.formats import Format

_DELAI = 120
_WINDOWS = (
    r"C:\Program Files\LibreOffice\program\soffice.exe",
    r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
)
# Un fichier reçu n'est pas fiable : ni macro, ni lien vers l'extérieur.
_REGLAGES = """<?xml version="1.0" encoding="UTF-8"?>
<oor:items xmlns:oor="http://openoffice.org/2001/registry"
 xmlns:xs="http://www.w3.org/2001/XMLSchema"
 xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance">
<item oor:path="/org.openoffice.Office.Common/Security/Scripting">
<prop oor:name="MacroSecurityLevel" oor:op="fuse"><value>3</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting">
<prop oor:name="DisableMacrosExecution" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting">
<prop oor:name="BlockUntrustedRefererLinks" oor:op="fuse"><value>true</value></prop></item>
<item oor:path="/org.openoffice.Office.Common/Security/Scripting">
<prop oor:name="DisableActiveContent" oor:op="fuse"><value>true</value></prop></item>
</oor:items>
"""


def trouver_libreoffice() -> str | None:
    """Cherche LibreOffice ; la variable KALAN_SOFFICE permet d'imposer un chemin."""
    impose = os.environ.get("KALAN_SOFFICE")
    if impose:
        return impose
    trouve = shutil.which("soffice") or shutil.which("libreoffice")
    return trouve or next((c for c in _WINDOWS if Path(c).is_file()), None)


def convertir(chemin: Path, format_reel: Format, dossier: Path) -> Path:
    """Écrit le PDF dans `dossier`, qui doit être vide et propre à cette conversion."""
    logiciel = trouver_libreoffice()
    if logiciel is None:
        raise ErreurKalan(
            CodeErreur.MODELE_INDISPONIBLE, "LibreOffice est nécessaire pour Word et Excel"
        )
    # Un nom neutre évite les surprises d'un nom reçu et donne la bonne extension.
    source = dossier / f"document.{format_reel.value}"
    shutil.copyfile(chemin, source)
    profil = dossier / "profil"
    (profil / "user").mkdir(parents=True)
    (profil / "user" / "registrymodifications.xcu").write_text(_REGLAGES, encoding="utf-8")
    if format_reel is Format.EXCEL_ANCIEN:
        source = _lancer(logiciel, profil, source, "xlsx")
    if source.suffix == ".xlsx":
        prepare = dossier / "prepare" / "document.xlsx"
        prepare.parent.mkdir()
        try:
            classeur.preparer(source, prepare)
        except (ET.ParseError, KeyError, ValueError, zipfile.BadZipFile) as erreur:
            raise ErreurKalan(CodeErreur.FICHIER_ENDOMMAGE, "Classeur illisible") from erreur
        source = prepare
    return _lancer(logiciel, profil, source, "pdf")


def _lancer(logiciel: str, profil: Path, source: Path, cible: str) -> Path:
    commande = [
        logiciel,
        f"-env:UserInstallation={profil.as_uri()}",
        "--headless",
        "--norestore",
        "--convert-to",
        cible,
        "--outdir",
        str(source.parent),
        str(source),
    ]
    try:
        subprocess.run(commande, capture_output=True, timeout=_DELAI, check=False)
    except subprocess.TimeoutExpired as erreur:
        raise ErreurKalan(
            CodeErreur.FICHIER_ENDOMMAGE, f"Conversion arrêtée après {_DELAI} secondes"
        ) from erreur
    except OSError as erreur:
        raise ErreurKalan(
            CodeErreur.MODELE_INDISPONIBLE, f"LibreOffice ne démarre pas : {erreur.strerror}"
        ) from erreur
    resultat = source.with_suffix(f".{cible}")
    if not resultat.is_file():
        raise ErreurKalan(CodeErreur.FICHIER_ENDOMMAGE, "Conversion impossible")
    return resultat
