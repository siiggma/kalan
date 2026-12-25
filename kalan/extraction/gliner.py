"""GLiNER2.5 : trouve une valeur d'après le nom du champ, sans libellé ni entraînement.

Le modèle tourne sur CPU avec ONNX Runtime, sans PyTorch. Il lit au plus 512 morceaux de mots à la
fois : une longue page est coupée entre deux lignes.
"""

import ctypes
import re
import sys
from collections.abc import Sequence
from contextlib import suppress
from pathlib import Path
from typing import Any

import numpy as np
import onnxruntime
from numpy.typing import NDArray
from tokenizers import Tokenizer

from kalan.extraction.libre import ModeleLibreIllisible, Reponse

ENCODEUR, TETE, MOTS = "encoder_int4.onnx", "boundary.onnx", "tokenizer.json"
_LONGUEUR = 512
_PASSAGES = 8
"""Au-delà, un contrat de cent pages bloquerait la file. Le début du document compte le plus."""
_MINIMUM = 0.1
_RETENUES = 3
# Le même découpage que celui de l'entraînement : une adresse ou un mot composé reste entier.
_MOT = re.compile(
    r"(?:https?://\S+|www\.\S+)|[a-z0-9._%+-]+@[a-z0-9.-]+\.[a-z]{2,}|@[a-z0-9_]+"
    r"|\w+(?:[-_]\w+)*|\S",
    re.I,
)

_Ids = list[int]


class Gliner:
    nom = "gliner"

    def __init__(self, dossier: Path, fils: int = 0) -> None:
        """`fils` : nombre de cœurs à utiliser. Zéro : ONNX Runtime décide."""
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = fils
        # Sans ces deux réglages, la mémoire du plus long document reste prise.
        options.enable_cpu_mem_arena = False
        options.enable_mem_pattern = False
        try:
            self._mots = Tokenizer.from_str((dossier / MOTS).read_text(encoding="utf-8"))
            self._encodeur, self._tete = (
                onnxruntime.InferenceSession(
                    str(dossier / fichier), options, providers=["CPUExecutionProvider"]
                )
                for fichier in (ENCODEUR, TETE)
            )
        except Exception as erreur:
            # ONNX Runtime et tokenizers ont leurs propres erreurs, sans parent commun.
            raise ModeleLibreIllisible(type(erreur).__name__) from None
        _rendre_la_memoire()

    def chercher(self, textes: Sequence[str], questions: Sequence[str]) -> dict[str, list[Reponse]]:
        """Les meilleures places de chaque question, de la plus sûre à la moins sûre."""
        demande, reperes = self._demander(questions)
        trouvees: dict[str, list[Reponse]] = {q: [] for q in questions}
        for passage in self._couper(textes, _LONGUEUR - len(demande))[:_PASSAGES]:
            for question, reponses in zip(
                questions, self._lire(demande, reperes, passage), strict=True
            ):
                trouvees[question] += reponses
        return {q: sorted(r, key=lambda x: -x.score)[:_RETENUES] for q, r in trouvees.items()}

    def _demander(self, questions: Sequence[str]) -> tuple[_Ids, list[int]]:
        ids = [i for t in ("(", "[P]", "entities", "(") for i in self._ids(t)]
        reperes = []
        for question in questions:
            reperes.append(len(ids))
            ids += self._ids("[E]") + self._ids(question)
        return ids + self._ids(")") + self._ids(")") + self._ids("[SEP_TEXT]"), reperes

    def _couper(self, textes: Sequence[str], place: int) -> list[list["_Mot"]]:
        passages: list[list[_Mot]] = [[]]
        occupe = 0
        for rang, texte in enumerate(textes):
            ligne = [
                _Mot(rang, m.start(), m.end(), self._ids(m[0].lower()))
                for m in _MOT.finditer(texte)
            ]
            taille = sum(len(m.ids) for m in ligne)
            if passages[-1] and occupe + taille > place:
                passages.append([])
                occupe = 0
            for mot in ligne:
                # Une ligne trop longue à elle seule est coupée entre deux mots.
                if occupe + len(mot.ids) > place:
                    passages.append([])
                    occupe = 0
                passages[-1].append(mot)
                occupe += len(mot.ids)
        return [p for p in passages if p]

    def _lire(
        self, demande: _Ids, reperes: list[int], passage: Sequence["_Mot"]
    ) -> list[list[Reponse]]:
        ids, premiers = list(demande), []
        for mot in passage:
            premiers.append(len(ids))
            ids += mot.ids
        etats = self._encodeur.run(
            None,
            {
                "input_ids": np.array([ids], np.int64),
                "attention_mask": np.ones((1, len(ids)), np.int64),
            },
        )[0]
        notes, places, valables, _ = self._tete.run(
            ["pair_logits", "candidate_indices", "candidate_valid", "null_logits"],
            {
                "token_states": etats[:, premiers],
                "text_mask": np.ones((1, len(premiers)), bool),
                "query_states": etats[:, reperes],
                "query_mask": np.ones((1, len(reperes)), bool),
            },
        )
        return [
            _retenir(notes[0, q], places[0, q], valables[0, q], passage)
            for q in range(len(reperes))
        ]

    def _ids(self, texte: str) -> _Ids:
        return list(self._mots.encode(texte, add_special_tokens=False).ids)


def _rendre_la_memoire() -> None:
    """Sous Linux, la place prise pendant le chargement (400 Mo) resterait sinon occupée."""
    if sys.platform == "linux":
        with suppress(OSError, AttributeError):
            ctypes.CDLL(None).malloc_trim(0)


class _Mot:
    __slots__ = ("debut", "fin", "ids", "ligne")

    def __init__(self, ligne: int, debut: int, fin: int, ids: _Ids) -> None:
        self.ligne, self.debut, self.fin, self.ids = ligne, debut, fin, ids


def _retenir(
    notes: NDArray[np.float32],
    places: NDArray[Any],
    valables: NDArray[np.bool_],
    passage: Sequence[_Mot],
) -> list[Reponse]:
    """Deux places qui se chevauchent : la meilleure reste."""
    scores = 1 / (1 + np.exp(-np.clip(notes, -50, 50)))
    retenues: list[Reponse] = []
    prises: list[tuple[int, int]] = []
    for i in np.argsort(-scores):
        debut, fin = int(places[i, 0]), int(places[i, 1])
        if scores[i] < _MINIMUM or len(retenues) == _RETENUES:
            break
        if not valables[i] or not debut < fin <= len(passage):
            continue
        if any(debut < b and fin > a for a, b in prises):
            continue
        prises.append((debut, fin))
        premier, dernier = passage[debut], passage[fin - 1]
        # Une valeur tient sur une ligne : à cheval sur deux, elle mélange deux zones.
        if premier.ligne == dernier.ligne:
            retenues.append(Reponse(premier.ligne, premier.debut, dernier.fin, float(scores[i])))
    return retenues
