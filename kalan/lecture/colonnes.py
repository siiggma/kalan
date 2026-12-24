"""Élargit les colonnes d'un classeur, pour qu'aucune valeur ne soit coupée dans le PDF.

Une cellule trop étroite cache la fin d'un texte et remplace un nombre par ###. Seules les
largeurs sont changées, dans la copie de travail : le reste du classeur est recopié tel quel.
"""

import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path

_LARGEUR_MAX = 100.0
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_FEUILLE = re.compile(r"xl/worksheets/[^/]+\.xml")
_COLS = re.compile(rb"<cols>.*?</cols>", re.DOTALL)

_Colonne = dict[str, str]


def elargir(source: Path, sortie: Path) -> None:
    with zipfile.ZipFile(source) as entree, zipfile.ZipFile(sortie, "w") as copie:
        textes = _textes_partages(entree)
        for element in entree.infolist():
            contenu = entree.read(element)
            if _FEUILLE.fullmatch(element.filename):
                contenu = _elargir_feuille(contenu, textes)
            copie.writestr(element.filename, contenu, zipfile.ZIP_DEFLATED)


def _textes_partages(archive: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    racine = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    return ["".join(t.text or "" for t in si.iter(f"{_NS}t")) for si in racine]


def _elargir_feuille(contenu: bytes, textes: list[str]) -> bytes:
    if b"<sheetData" not in contenu:
        return contenu
    racine = ET.fromstring(contenu)
    besoins = _besoins(racine, textes)
    if not besoins:
        return contenu
    existantes = [dict(c.attrib) for c in racine.iter(f"{_NS}col")]
    colonnes = _fusionner(existantes, besoins)
    balises = "".join(
        "<col " + " ".join(f'{cle}="{valeur}"' for cle, valeur in c.items()) + "/>"
        for c in colonnes
    )
    bloc = f"<cols>{balises}</cols>".encode()
    if _COLS.search(contenu):
        return _COLS.sub(lambda _: bloc, contenu, count=1)
    return contenu.replace(b"<sheetData", bloc + b"<sheetData", 1)


def _besoins(racine: ET.Element, textes: list[str]) -> dict[int, float]:
    besoins: dict[int, float] = {}
    for cellule in racine.iter(f"{_NS}c"):
        lettres = re.match(r"[A-Z]+", cellule.get("r", ""))
        if not lettres:
            continue
        valeur = cellule.findtext(f"{_NS}v") or ""
        genre = cellule.get("t")
        if genre == "s" and valeur.isdigit() and int(valeur) < len(textes):
            valeur = textes[int(valeur)]
        elif genre == "inlineStr":
            valeur = "".join(t.text or "" for t in cellule.iter(f"{_NS}t"))
        if not valeur:
            continue
        longueur = max(len(ligne) for ligne in valeur.splitlines() or [""])
        # Un nombre peut s'afficher avec des espaces, des décimales et une monnaie.
        besoin = longueur * 1.25 + 2 if genre in ("s", "inlineStr", "str") else longueur + 12
        numero = _numero(lettres.group())
        besoins[numero] = max(besoins.get(numero, 0.0), min(besoin, _LARGEUR_MAX))
    return besoins


def _numero(lettres: str) -> int:
    numero = 0
    for lettre in lettres:
        numero = numero * 26 + ord(lettre) - ord("A") + 1
    return numero


def _fusionner(existantes: list[_Colonne], besoins: dict[int, float]) -> list[_Colonne]:
    """Garde les réglages existants et n'augmente que les colonnes trop étroites."""
    reste = dict(besoins)
    resultat: list[_Colonne] = []
    for colonne in existantes:
        debut, fin = int(colonne["min"]), int(colonne["max"])
        for numero in sorted(n for n in reste if debut <= n <= fin):
            if numero > debut:
                resultat.append(colonne | {"min": str(debut), "max": str(numero - 1)})
            largeur = max(float(colonne.get("width", 0)), reste.pop(numero))
            resultat.append(colonne | _reglage(numero, largeur))
            debut = numero + 1
        if debut <= fin:
            resultat.append(colonne | {"min": str(debut), "max": str(fin)})
    resultat += [_reglage(numero, largeur) for numero, largeur in reste.items()]
    return sorted(resultat, key=lambda c: int(c["min"]))


def _reglage(numero: int, largeur: float) -> _Colonne:
    return {
        "min": str(numero),
        "max": str(numero),
        "width": f"{largeur:.2f}",
        "customWidth": "1",
    }
