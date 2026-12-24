"""Prépare un classeur pour que le PDF montre chaque valeur, et chaque ligne sur une page.

Une cellule trop étroite cache la fin d'un texte et remplace un nombre par ###. Un tableau
trop large est coupé entre deux pages. Seules les largeurs et la mise en page sont changées,
dans la copie de travail : le reste du classeur est recopié tel quel.
"""

import re
import xml.etree.ElementTree as ET
import zipfile
from pathlib import Path
from xml.sax.saxutils import quoteattr

_LARGEUR_MAX = 100.0
_NS = "{http://schemas.openxmlformats.org/spreadsheetml/2006/main}"
_FEUILLE = re.compile(r"xl/worksheets/[^/]+\.xml")
_SHEETPR = re.compile(rb"<sheetPr\b[^>]*?(?:/>|>(?P<interieur>.*?)</sheetPr>)", re.DOTALL)
_PAGESETUP = re.compile(rb"<pageSetup\b[^>]*/>")
_APRES_PAGE = (
    "headerFooter",
    "rowBreaks",
    "colBreaks",
    "customProperties",
    "cellWatches",
    "ignoredErrors",
    "smartTags",
    "drawing",
    "legacyDrawing",
    "legacyDrawingHF",
    "picture",
    "oleObjects",
    "controls",
    "webPublishItems",
    "tableParts",
    "extLst",
)
_COLS = re.compile(rb"<cols>.*?</cols>", re.DOTALL)

_Colonne = dict[str, str]


def preparer(source: Path, sortie: Path) -> None:
    with zipfile.ZipFile(source) as entree, zipfile.ZipFile(sortie, "w") as copie:
        textes = _textes_partages(entree)
        for element in entree.infolist():
            contenu = entree.read(element)
            if _FEUILLE.fullmatch(element.filename):
                contenu = _preparer_feuille(contenu, textes)
            copie.writestr(element.filename, contenu, zipfile.ZIP_DEFLATED)


def _textes_partages(archive: zipfile.ZipFile) -> list[str]:
    if "xl/sharedStrings.xml" not in archive.namelist():
        return []
    racine = ET.fromstring(archive.read("xl/sharedStrings.xml"))
    return ["".join(t.text or "" for t in si.iter(f"{_NS}t")) for si in racine]


def _preparer_feuille(contenu: bytes, textes: list[str]) -> bytes:
    if b"<sheetData" not in contenu:
        return contenu
    racine = ET.fromstring(contenu)
    besoins = _besoins(racine, textes)
    if not besoins:
        return contenu
    existantes = [dict(c.attrib) for c in racine.iter(f"{_NS}col")]
    colonnes = _fusionner(existantes, besoins)
    balises = "".join(
        "<col" + "".join(f" {cle}={quoteattr(valeur)}" for cle, valeur in c.items()) + "/>"
        for c in colonnes
    )
    bloc = f"<cols>{balises}</cols>".encode()
    if _COLS.search(contenu):
        contenu = _COLS.sub(lambda _: bloc, contenu, count=1)
    else:
        contenu = contenu.replace(b"<sheetData", bloc + b"<sheetData", 1)
    return _ajuster_a_la_page(contenu, racine)


def _ajuster_a_la_page(contenu: bytes, racine: ET.Element) -> bytes:
    """Demande une page en largeur, et autant de pages que nécessaire en hauteur."""
    reglage = racine.find(f"{_NS}sheetPr")
    enfants = b"" if reglage is None else _enfants_de_sheetpr(contenu)
    attributs = "" if reglage is None else _attributs(reglage)
    debut = f"<sheetPr{attributs}>".encode() + enfants + b'<pageSetUpPr fitToPage="1"/></sheetPr>'
    if reglage is None:
        contenu = re.sub(rb"(<worksheet\b[^>]*>)", lambda m: m[1] + debut, contenu, count=1)
    else:
        contenu = _SHEETPR.sub(lambda _: debut, contenu, count=1)

    contenu = _PAGESETUP.sub(b"", contenu)
    page = b'<pageSetup orientation="landscape" fitToWidth="1" fitToHeight="0"/>'
    apres = contenu.index(b"</sheetData>") if b"</sheetData>" in contenu else 0
    marges = re.compile(rb"<pageMargins\b[^>]*/>").search(contenu, apres)
    if marges:
        return contenu[: marges.end()] + page + contenu[marges.end() :]
    # Le format impose un ordre : la mise en page vient avant ces éléments.
    suivants = [e.tag.removeprefix(_NS) for e in racine if e.tag.removeprefix(_NS) in _APRES_PAGE]
    balise = f"<{suivants[0]}".encode() if suivants else b"</worksheet>"
    place = contenu.rfind(balise)
    return contenu[:place] + page + contenu[place:]


def _enfants_de_sheetpr(contenu: bytes) -> bytes:
    bloc = _SHEETPR.search(contenu)
    interieur = (bloc["interieur"] if bloc else None) or b""
    return re.sub(rb"<pageSetUpPr\b[^>]*/>", b"", interieur)


def _attributs(element: ET.Element) -> str:
    return "".join(f" {cle}={quoteattr(valeur)}" for cle, valeur in element.attrib.items())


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
