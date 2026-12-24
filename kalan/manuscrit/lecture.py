"""Remplit les champs manuscrits d'un document déjà analysé."""

from collections.abc import Callable, Sequence

import cv2
import numpy as np

from kalan.extraction import dates
from kalan.extraction.regles import respecte
from kalan.manuscrit import Ecrit, LecteurManuscrit, zones
from kalan.manuscrit.zones import Zone
from kalan.modeles import Champ, Document, Mot, Page
from kalan.ocr import Image
from kalan.types import ChampAttendu, TypeAttendu
from kalan.valeurs import GenreChamp, ValeurRefusee, normaliser

ImagePage = Callable[[int], bytes]
"""Donne l'image JPEG d'une page, redressée comme les positions des mots."""


def lire(
    document: Document, attendu: TypeAttendu, image: ImagePage, lecteur: LecteurManuscrit
) -> Document:
    """Rend un nouveau document. Les champs imprimés ne changent pas."""
    ouvertes: dict[int, Image] = {}

    def ouvrir(numero: int) -> Image:
        if numero not in ouvertes:
            ouvertes.clear()
            lue = cv2.imdecode(np.frombuffer(image(numero), np.uint8), cv2.IMREAD_COLOR)
            if lue is None:
                raise ValueError(f"Page {numero} : image illisible")
            ouvertes[numero] = np.asarray(lue, dtype=np.uint8)
        return ouvertes[numero]

    places: dict[str, list[Zone]] = {}
    for page in document.pages:
        for cle, trouvees in zones.possibles(page, attendu.champs).items():
            places.setdefault(cle, []).extend(trouvees)
    pages = {p.numero: p for p in document.pages}
    champs = {c.cle: c for c in document.champs}
    gardes = {m for c in document.champs for m in c.mots}
    for rang, champ in enumerate((c for c in attendu.champs if c.manuscrit), 1):
        champs[champ.cle], ecrit = _lire_un(
            champ, places.get(champ.cle, []), ouvrir, lecteur, pages, rang
        )
        if ecrit:
            numero, mot = ecrit
            pages[numero] = _placer(pages[numero], mot, gardes)
            gardes.add(mot.id)
    return document.model_copy(
        update={"pages": list(pages.values()), "champs": list(champs.values())}
    )


def _lire_un(
    champ: ChampAttendu,
    possibles: Sequence[Zone],
    ouvrir: Callable[[int], Image],
    lecteur: LecteurManuscrit,
    pages: dict[int, Page],
    rang: int,
) -> tuple[Champ, tuple[int, Mot] | None]:
    vide = Champ(cle=champ.cle, texte_lu=None, valeur=None, origine="recuperation")
    if not possibles:
        return vide.model_copy(update={"raison": "Libellé introuvable"}), None
    for zone in possibles:
        trace = zones.encre(ouvrir(zone.page), zone.position)
        if trace is None:
            continue
        position, coupe = trace
        ecrit = lecteur.lire(coupe)
        if not ecrit.texte.strip() or not ecrit.complet:
            raison = "L'écriture n'a pas pu être lue"
            return vide.model_copy(update={"modele": lecteur.nom, "raison": raison}), None
        texte = " ".join(ecrit.texte.split())
        mot = Mot(
            id=f"p{zone.page}h{rang}",
            texte=texte,
            position=position,
            score=round(ecrit.score, 4),
            manuscrit=True,
        )
        return _valeur(champ, mot, ecrit, lecteur.nom, pages[zone.page].langue), (zone.page, mot)
    return vide.model_copy(update={"raison": "Rien n'est écrit dans cette zone"}), None


def _valeur(champ: ChampAttendu, mot: Mot, ecrit: Ecrit, modele: str, langue: str | None) -> Champ:
    valeur: str | None
    raison: str | None = None
    try:
        if champ.genre is GenreChamp.DATE:
            valeur, raison = dates.lire(mot.texte, langue)
        else:
            valeur = normaliser(champ.genre, mot.texte, champ.options)
    except ValeurRefusee as refus:
        valeur, raison = None, str(refus)
    if valeur and champ.forme and not respecte(champ.forme, valeur):
        valeur, raison = None, "La valeur lue n'a pas la forme attendue"
    return Champ(
        cle=champ.cle,
        texte_lu=mot.texte,
        valeur=valeur or None,
        origine="recuperation",
        mots=[mot.id],
        modele=modele,
        score=mot.score if valeur else 0,
        raison=raison,
    )


def _placer(page: Page, mot: Mot, gardes: set[str]) -> Page:
    """L'écriture remplace ce que l'OCR de l'imprimé avait cru lire au même endroit."""
    g, h, d, b = mot.position

    def recouvert(m: Mot) -> bool:
        x, y = (m.position[0] + m.position[2]) / 2, (m.position[1] + m.position[3]) / 2
        return m.id not in gardes and g <= x <= d and h <= y <= b

    mots = [m for m in page.mots if not recouvert(m)]
    milieu = (h + b) / 2
    rang = next((i for i, m in enumerate(mots) if m.position[1] > milieu), len(mots))
    return page.model_copy(update={"mots": [*mots[:rang], mot, *mots[rang:]]})
