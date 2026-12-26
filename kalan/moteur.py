"""Point d'entrée unique de Kalan."""

import hashlib
import logging
import queue
import tempfile
from collections.abc import Callable, Generator, Iterator, Sequence
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from itertools import batched
from pathlib import Path

import cv2
import numpy as np

from kalan import chaine, langue, profils
from kalan.controle.regles import Contexte
from kalan.erreurs import CodeErreur, ErreurKalan
from kalan.lecture import bureautique, dessins, images, nettoyage, pdf
from kalan.lecture.formats import Format, Limites, verifier
from kalan.lecture.pdf import PageSource
from kalan.manuscrit import LecteurManuscrit
from kalan.manuscrit import lecture as manuscrit
from kalan.manuscrit.lecture import ImagePage
from kalan.modeles import Document, ErreurPage, Mot, Page
from kalan.ocr import Boite, Image, MoteurOcr, recouvre
from kalan.ocr.ppocr import PpOcr
from kalan.types import TypeAttendu

_technique = logging.getLogger(__name__)
LANGUES = ("fr", "en")
_SCORE_FLOU = 0.75
_COTE_APERCU = 1800
_SCORE_DANS_UNE_IMAGE = 0.6
"""Un dessin sans texte donne parfois des lettres au hasard, avec un score faible."""
_MARGE_IMAGE = 16
_IMAGE_UNIE = 3.0

Voir = Callable[[int, bytes], None]
"""Reçoit le numéro et l'image JPEG de chaque page, redressée comme les positions des mots."""


class Kalan:
    def __init__(
        self,
        profil: str | profils.Profil = "auto",
        langues: Sequence[str] = LANGUES,
        limites: Limites | None = None,
        ocr: Callable[[profils.Profil], MoteurOcr] = PpOcr,
    ) -> None:
        inconnues = set(langues) - set(LANGUES)
        if inconnues:
            raise ValueError(f"Langue non prise en charge : {', '.join(sorted(inconnues))}")
        self.profil = profils.choisir(profil) if isinstance(profil, str) else profil
        self.langues = tuple(langues)
        self.limites = limites or Limites()
        self._fabrique = ocr
        self._libres: queue.SimpleQueue[MoteurOcr] = queue.SimpleQueue()

    def lire(
        self,
        chemin: str | Path,
        voir: Voir | None = None,
        avancer: Callable[[int], None] | None = None,
    ) -> Document:
        """Lit un fichier. L'original n'est jamais modifié.

        `avancer` reçoit le nombre de pages déjà lues. Une erreur qu'il lève arrête la lecture.
        """
        chemin = Path(chemin)
        format_reel = verifier(chemin, self.limites)
        with chemin.open("rb") as fichier:
            empreinte = hashlib.file_digest(fichier, "sha256").hexdigest()
        document = Document(document=empreinte[:16])
        with (
            tempfile.TemporaryDirectory(prefix="kalan-", ignore_cleanup_errors=True) as dossier,
            closing(self._ouvrir(chemin, format_reel, Path(dossier), bool(voir))) as sources,
        ):
            document.pages = self._lire_pages(sources, document.avertissements, voir, avancer)
        if format_reel in (Format.EXCEL, Format.EXCEL_ANCIEN):
            document.avertissements += [
                f"Page {page.numero} : un nombre est caché, sa colonne est trop étroite"
                for page in document.pages
                if any(set(mot.texte) == {"#"} and len(mot.texte) > 1 for mot in page.mots)
            ]
        return document

    def analyser(
        self,
        document: Document,
        types: Sequence[TypeAttendu],
        type_impose: str | None = None,
        contexte: Contexte | None = None,
        aides: chaine.Aides | None = None,
    ) -> Document:
        """Reconnaît le type, extrait les champs et les contrôle."""
        return chaine.analyser(document, types, type_impose, contexte, aides)

    def lire_manuscrit(
        self,
        document: Document,
        attendu: TypeAttendu,
        image: ImagePage,
        lecteur: LecteurManuscrit,
    ) -> Document:
        """Lit les champs écrits à la main d'un document déjà analysé."""
        return manuscrit.lire(document, attendu, image, lecteur)

    def _ouvrir(
        self, chemin: Path, format_reel: Format, dossier: Path, montrer: bool
    ) -> Generator[PageSource]:
        if format_reel is Format.IMAGE:
            return images.ouvrir(chemin, self.limites)
        if format_reel.bureautique:
            chemin = bureautique.convertir(chemin, format_reel, dossier)
        return pdf.ouvrir(chemin, self.limites, montrer)

    def _lire_pages(
        self,
        sources: Iterator[PageSource],
        avertissements: list[str],
        voir: Voir | None,
        avancer: Callable[[int], None] | None,
    ) -> list[Page]:
        pages: list[Page] = []
        largeur = self.profil.pages_en_parallele
        with ThreadPoolExecutor(largeur) as fils:
            # Les pages sont préparées par petits groupes, pour borner la mémoire.
            for groupe in batched(sources, largeur):
                for lue in fils.map(self._lire_page, groupe):
                    page, image = lue
                    pages.append(page)
                    if voir and image is not None:
                        voir(page.numero, _apercu(image))
                    if avancer:
                        avancer(len(pages))
        return pages

    def _lire_page(self, source: PageSource) -> tuple[Page, Image | None]:
        page = Page(numero=source.numero, largeur=source.largeur, hauteur=source.hauteur)
        if source.erreur:
            return _illisible(page, source.erreur), None
        image = source.image
        if source.mots is not None:
            page.source = "texte"
            page.mots = [
                Mot(
                    id=_id(page, i),
                    texte=m.texte,
                    position=m.position,
                    score=None,
                    vertical=m.vertical,
                )
                for i, m in enumerate(source.mots, 1)
            ]
            if image is not None and source.images:
                self._lire_images_posees(page, image, source.images)
        elif image is not None:
            image = self._lire_image(page, image)
        if image is not None:
            page.codes = dessins.codes(image, page.numero)
            page.traits = dessins.traits(image)
            page.dessins_lus = True
            page.cases = dessins.cases(image)
            page.encres = dessins.encres(image, page.mots, page.cases)
        page.langue = langue.reconnaitre((m.texte for m in page.mots), self.langues)
        return page, image

    def _lire_image(self, page: Page, image: Image) -> Image:
        """Remplit la page, et rend son image redressée."""
        page.source = "ocr"
        if nettoyage.est_vide(image):
            _illisible(page, "Page vide")
            return image
        ocr = self._emprunter()
        try:
            prete = nettoyage.preparer(image, ocr)
            lus = ocr.lire(prete.image)
        finally:
            self._libres.put(ocr)
        page.modele = ocr.nom
        page.rotation = prete.rotation
        hauteur, largeur = prete.image.shape[:2]
        points_par_pixel = page.largeur / image.shape[1]
        page.largeur = round(largeur * points_par_pixel, 2)
        page.hauteur = round(hauteur * points_par_pixel, 2)
        for i, lu in enumerate(lus, 1):
            g, h, d, b = lu.boite
            position = (
                _fraction(g / largeur),
                _fraction(h / hauteur),
                _fraction(d / largeur),
                _fraction(b / hauteur),
            )
            page.mots.append(
                Mot(
                    id=_id(page, i),
                    texte=lu.texte,
                    position=position,
                    score=round(lu.score, 4),
                    vertical=lu.vertical,
                )
            )
        if not lus:
            _illisible(page, "Aucun texte trouvé")
        elif prete.nettete < nettoyage.SEUIL_NETTETE and _score_moyen(page) < _SCORE_FLOU:
            # Les mots sont gardés : ils peuvent aider la personne qui vérifie.
            _illisible(page, "Scan trop flou")
        return prete.image

    def _lire_images_posees(self, page: Page, image: Image, boites: Sequence[Boite]) -> None:
        """Ajoute le texte d'un logo ou d'un tampon, après celui du fichier."""
        hauteur, largeur = image.shape[:2]
        deja = [m.position for m in page.mots]
        ocr = self._emprunter()
        try:
            for gauche, haut, droite, bas in boites:
                x, y = int(gauche * largeur), int(haut * hauteur)
                morceau = image[y : round(bas * hauteur), x : round(droite * largeur)]
                if morceau.size == 0 or morceau.std() < _IMAGE_UNIE:
                    continue
                bord = (_MARGE_IMAGE,) * 4
                entoure = cv2.copyMakeBorder(morceau, *bord, cv2.BORDER_REPLICATE)
                for lu in ocr.lire(np.asarray(entoure, dtype=np.uint8)):
                    g, h, d, b = lu.boite
                    position = (
                        _fraction((x + g - _MARGE_IMAGE) / largeur),
                        _fraction((y + h - _MARGE_IMAGE) / hauteur),
                        _fraction((x + d - _MARGE_IMAGE) / largeur),
                        _fraction((y + b - _MARGE_IMAGE) / hauteur),
                    )
                    # Un texte du fichier peut être écrit par-dessus l'image : il est déjà lu.
                    if lu.score < _SCORE_DANS_UNE_IMAGE or recouvre(position, deja):
                        continue
                    page.modele = ocr.nom
                    rang = len(page.mots) + 1
                    page.mots.append(
                        Mot(
                            id=_id(page, rang),
                            texte=lu.texte,
                            position=position,
                            score=round(lu.score, 4),
                            vertical=lu.vertical,
                        )
                    )
        finally:
            self._libres.put(ocr)

    def _emprunter(self) -> MoteurOcr:
        """Un moteur par page en cours. Le premier n'est chargé que s'il faut un OCR."""
        try:
            return self._libres.get_nowait()
        except queue.Empty:
            pass
        try:
            return self._fabrique(self.profil)
        except ErreurKalan:
            secours = self.profil.de_secours()
            if secours is None:
                raise
            _technique.warning("OpenVINO ne se charge pas : lecture avec ONNX Runtime")
            ocr = self._fabrique(secours)
            self.profil = secours
            return ocr


def _id(page: Page, rang: int) -> str:
    return f"p{page.numero}m{rang}"


def _fraction(valeur: float) -> float:
    return round(min(1.0, max(0.0, valeur)), 5)


def _illisible(page: Page, message: str) -> Page:
    page.erreur = ErreurPage(code=CodeErreur.PAGE_ILLISIBLE, message=message)
    return page


def _apercu(image: Image) -> bytes:
    echelle = min(1.0, _COTE_APERCU / max(image.shape[:2]))
    if echelle < 1:
        reduite = cv2.resize(image, None, fx=echelle, fy=echelle, interpolation=cv2.INTER_AREA)
        image = np.asarray(reduite, dtype=np.uint8)
    return cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()


def _score_moyen(page: Page) -> float:
    return sum(m.score or 0.0 for m in page.mots) / len(page.mots)


__all__ = ["ErreurKalan", "Kalan"]
