"""NuExtract 3 relit le texte déjà lu et rend un objet JSON : une valeur par champ demandé."""

import json
import re
from collections.abc import Mapping, Sequence
from pathlib import Path

from kalan.extraction.second import Question
from kalan.llama import Llama
from kalan.valeurs import GenreChamp

_CONTEXTE = 8192
_TEXTE_MAXIMUM = 12_000
"""En signes. Le début et la fin d'un long document portent presque toujours les champs."""
_GENRES = {GenreChamp.DATE: "date", GenreChamp.MONTANT: "number"}
_INUTILE = re.compile(r"p[ée]nalit|indemnit|escompte|recouvrement", re.I)


class NuExtract(Llama):
    nom = "nuextract"
    montre = "Le second lecteur"

    def __init__(self, programme: Path, modele: Path, fils: int = 0, gpu: bool = False) -> None:
        options = ["-c", str(_CONTEXTE), "--jinja", "--cache-ram", "0"]
        super().__init__(programme, modele, options=options, fils=fils, gpu=gpu)

    def lire(self, textes: Sequence[str], questions: Mapping[str, Question]) -> dict[str, str]:
        modele = {
            nom: q.options or _GENRES.get(q.genre, "verbatim-string")
            for nom, q in questions.items()
        }
        contenu, _ = self._choix(
            {
                "messages": [
                    {"role": "user", "content": [{"type": "text", "text": _preparer(textes)}]}
                ],
                "temperature": 0,
                "max_tokens": 60 * len(questions) + 60,
                "chat_template_kwargs": {
                    "template": json.dumps(modele, ensure_ascii=False),
                    "enable_thinking": False,
                },
            }
        )
        try:
            # Un nombre garde ses décimales écrites : jamais de passage par un flottant.
            rendu = json.loads(
                contenu[contenu.find("{") : contenu.rfind("}") + 1], parse_float=str, parse_int=str
            )
        except ValueError:
            return {}
        return {n: v for n, v in rendu.items() if n in questions and isinstance(v, str) and v}


def _preparer(textes: Sequence[str]) -> str:
    utiles = [t for t in textes if len(t.strip()) > 2 and not _INUTILE.search(t)]
    texte = "\n".join(utiles)
    if len(texte) <= _TEXTE_MAXIMUM:
        return texte
    moitie = _TEXTE_MAXIMUM // 2
    return texte[:moitie] + "\n" + texte[-moitie:]
