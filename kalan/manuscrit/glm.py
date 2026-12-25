"""GLM-OCR lit une petite image écrite à la main."""

import base64
import math
from pathlib import Path

import cv2

from kalan.llama import LectureIndisponible, Llama
from kalan.manuscrit import Ecrit
from kalan.ocr import Image

_CONSIGNE = "Text Recognition:"
_JETONS = 128
"""Un champ court. Un modèle qui dépasse tourne en rond."""
_COTE_MINIMUM = 56


class GlmOcr(Llama):
    nom = "glm-ocr"
    montre = "Le modèle du manuscrit"

    def __init__(
        self,
        programme: Path,
        modele: Path,
        vision: Path,
        fils: int = 0,
        gpu: bool = False,
        demarrage: float = 180,
        delai: float = 300,
    ) -> None:
        options = ["--mmproj", str(vision), "-c", "4096", "--flash-attn", "off"]
        super().__init__(programme, modele, [vision], options, fils, gpu, demarrage, delai)

    def lire(self, image: Image) -> Ecrit:
        hauteur, largeur = image.shape[:2]
        echelle = max(1.0, _COTE_MINIMUM / min(hauteur, largeur))
        if echelle > 1:
            image = cv2.resize(image, None, fx=echelle, fy=echelle, interpolation=cv2.INTER_CUBIC)  # type: ignore[assignment]
        png = base64.b64encode(cv2.imencode(".png", image)[1].tobytes()).decode("ascii")
        contenu = [
            {"type": "image_url", "image_url": {"url": f"data:image/png;base64,{png}"}},
            {"type": "text", "text": _CONSIGNE},
        ]
        texte, choix = self._choix(
            {
                "messages": [{"role": "user", "content": contenu}],
                "temperature": 0,
                "max_tokens": _JETONS,
                "logprobs": True,
            }
        )
        try:
            sondes = [float(j["logprob"]) for j in (choix.get("logprobs") or {})["content"]]
        except (KeyError, TypeError, ValueError):
            raise LectureIndisponible(f"{self.montre} a mal répondu") from None
        # Le signe le moins sûr décide : un seul chiffre faux rend la valeur fausse.
        score = min(1.0, math.exp(min(sondes))) if sondes else 0.0
        return Ecrit(texte, score, complet=choix.get("finish_reason") == "stop")
