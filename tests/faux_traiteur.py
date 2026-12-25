"""Lecteur d'essai : le contenu du fichier dit ce qu'il doit faire."""

import os
import socket
import time
from collections.abc import Mapping, Sequence
from pathlib import Path

from kalan.contrat import Resultat
from kalan.erreurs import CodeErreur, ErreurKalan
from kalan.extraction.second import Question, SecondLecteur
from kalan.llama import LectureIndisponible
from kalan.manuscrit import Ecrit, LecteurManuscrit
from kalan.modeles import Document, Mot, Page
from kalan.ocr import Image
from kalan.service.ouvrier import Dire, Imprime, Lent, Outils, Travail


class Faux:
    def __init__(self, outils: Outils) -> None:
        self._outils = outils

    def au_repos(self) -> None: ...

    def traiter(self, travail: Travail, dire: Dire) -> tuple[Resultat, bool]:
        ordre, *reste = (travail.dossier / travail.fichier).read_text(encoding="utf-8").split()
        dire("lecture", image=(1, b"image-secrete"))
        dire("lecture", pages=1)
        match ordre:
            case "mourir":
                os._exit(1)
            case "mourir_une_fois":
                # Le premier essai laisse une marque hors du dossier du document.
                marque = travail.dossier.parent / f"{travail.dossier.name}.marque"
                if not marque.exists():
                    marque.touch()
                    os._exit(1)
                marque.unlink()
            case "bloquer":
                time.sleep(600)
            case "pages":
                for page in range(2, 600):
                    time.sleep(0.05)
                    dire("lecture", pages=page)
            case "refuser":
                raise ErreurKalan(CodeErreur.FICHIER_PROTEGE, "PDF avec mot de passe")
            case "planter":
                raise ValueError(f"valeur {reste}")
        mots = [Mot(id="p1m1", texte=" ".join(reste), position=(0, 0, 1, 1), score=1)]
        pages = [Page(numero=n, largeur=1, hauteur=1, mots=mots) for n in (1, 2, 3)]
        document = Document(document="x", pages=pages)
        return Resultat(
            id="", version_kalan="0", document=document, durees_ms={"lecture": 5}
        ), False


class Panne:
    def __init__(self, outils: Outils) -> None:
        raise RuntimeError("aucun modèle")


class SansReseau(Imprime):
    """Le vrai lecteur, dans un processus où tout appel au réseau est noté puis refusé."""

    def __init__(self, outils: Outils) -> None:
        def bloquer(*_: object, **__: object) -> None:
            (outils.modeles or Path()).with_name("reseau").touch()
            raise OSError("réseau interdit")

        socket.getaddrinfo = bloquer  # type: ignore[assignment]
        socket.socket.connect = bloquer  # type: ignore[assignment,method-assign]
        socket.socket.connect_ex = bloquer  # type: ignore[assignment,method-assign]
        super().__init__(outils)


class FausseEcriture(Lent):
    def _glm(self) -> LecteurManuscrit:
        return Main()

    def _nuextract(self) -> SecondLecteur:
        return Relecture()


class Main:
    nom = "faux"

    def lire(self, image: Image) -> Ecrit:
        return Ecrit("Essai Marie", 0.6)


class Relecture:
    nom = "relecture"

    def lire(self, textes: Sequence[str], questions: Mapping[str, Question]) -> dict[str, str]:
        if any("sans second" in t for t in textes):
            raise LectureIndisponible("arrêté")
        return {"numero_de_facture": "FA-1", "client": "Personne Absente"}
