"""Fait tourner un modèle appris, et rapproche ses réponses de celles des règles."""

import json
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

import numpy as np
import onnxruntime
from numpy.typing import NDArray
from pydantic import ValidationError
from tokenizers import Tokenizer

from kalan.appris import DESACCORD, ModeleIllisible
from kalan.appris.decoupage import decouper, entrees
from kalan.appris.donnees import RIEN, Carte
from kalan.classement.regles import ClasseurRegles
from kalan.extraction.conversion import convertir
from kalan.extraction.regles import ExtracteurRegles
from kalan.modeles import Champ, Mot, Page, TypeReconnu
from kalan.types import ChampAttendu, TypeAttendu

CARTE, MODELE, MOTS = "carte.json", "modele.onnx", "mots.json"
_LOT = 8
_DOUTE = 0.5
Notes = NDArray[np.float32]


@dataclass(frozen=True)
class _Lecture:
    types: Notes
    """Une note par type connu."""
    mots: dict[int, Notes]
    """Par page : une ligne par mot, une colonne par étiquette."""


class ModeleOnnx:
    def __init__(self, dossier: Path, fils: int = 0) -> None:
        options = onnxruntime.SessionOptions()
        options.intra_op_num_threads = fils
        try:
            self.carte = Carte.model_validate_json((dossier / CARTE).read_text(encoding="utf-8"))
            self._mots = Tokenizer.from_str((dossier / MOTS).read_text(encoding="utf-8"))
            self._session = onnxruntime.InferenceSession(
                (dossier / MODELE).read_bytes(), options, providers=["CPUExecutionProvider"]
            )
        except (OSError, ValidationError, json.JSONDecodeError) as erreur:
            raise ModeleIllisible(type(erreur).__name__) from None
        except Exception as erreur:
            # ONNX Runtime et tokenizers ont leurs propres erreurs, sans parent commun.
            raise ModeleIllisible(type(erreur).__name__) from None
        self.nom = self.carte.nom
        self._derniere: tuple[Sequence[Page], _Lecture] | None = None

    def classeur(self) -> "ClasseurAppris":
        return ClasseurAppris(self)

    def extracteur(self) -> "ExtracteurAppris":
        return ExtracteurAppris(self)

    def lire(self, pages: Sequence[Page]) -> _Lecture:
        """Le classement et l'extraction se servent du même passage dans le modèle."""
        if self._derniere and self._derniere[0] is pages:
            return self._derniere[1]
        lecture = self._lire(pages)
        self._derniere = (pages, lecture)
        return lecture

    def _lire(self, pages: Sequence[Page]) -> _Lecture:
        morceaux = [
            morceau
            for page in pages
            for morceau in decouper(page, [self._signes(m.texte) for m in page.mots], self.carte)
        ]
        etiquettes = len(self.carte.etiquettes)
        mots = {p.numero: np.zeros((len(p.mots), etiquettes), np.float32) for p in pages}
        types: list[Notes] = []
        for i in range(0, len(morceaux), _LOT):
            lot = morceaux[i : i + _LOT]
            notes_types, notes_mots = self._session.run(["types", "mots"], entrees(lot, self.carte))
            types.extend(_parts(notes_types))
            for morceau, notes in zip(lot, _parts(notes_mots), strict=True):
                for rang, place in morceau.mots.items():
                    ici = mots[morceau.page][rang]
                    # Un mot vu dans deux morceaux garde la réponse la plus sûre.
                    if notes[place].max() > ici.max():
                        mots[morceau.page][rang] = notes[place]
        vide = np.zeros(len(self.carte.types), np.float32)
        return _Lecture(np.mean(types, axis=0) if types else vide, mots)

    def _signes(self, texte: str) -> list[int]:
        return list(self._mots.encode(texte, add_special_tokens=False).ids)


def _parts(notes: NDArray[np.float32]) -> Notes:
    """Des notes brutes vers des parts entre 0 et 1."""
    exp = np.exp(notes - notes.max(axis=-1, keepdims=True))
    return np.asarray(exp / exp.sum(axis=-1, keepdims=True), np.float32)


class ClasseurAppris:
    def __init__(self, modele: ModeleOnnx) -> None:
        self.nom, self._modele = modele.nom, modele

    def classer(self, pages: Sequence[Page], types: Sequence[TypeAttendu]) -> TypeReconnu:
        regles = ClasseurRegles().classer(pages, types)
        voulus = {t.code for t in types}
        notes = self._modele.lire(pages).types
        connus = [
            (float(note), code)
            for code, note in zip(self._modele.carte.types, notes, strict=True)
            if code in voulus
        ]
        note, code = max(connus, default=(0.0, None))
        if code is None or note < _DOUTE or code == regles.valeur:
            meilleur = max(regles.score, note) if code == regles.valeur else regles.score
            return regles.model_copy(update={"score": round(meilleur, 4)})
        if regles.valeur is None:
            return TypeReconnu(valeur=code, score=round(note, 4), modele=self.nom)
        # Un type que le modèle n'a jamais vu peut lui ressembler : la personne choisit.
        return regles.model_copy(update={"score": _DOUTE, "raison": DESACCORD})


class ExtracteurAppris:
    def __init__(self, modele: ModeleOnnx) -> None:
        self.nom, self._modele = modele.nom, modele

    def extraire(self, pages: Sequence[Page], attendu: TypeAttendu) -> list[Champ]:
        regles = {c.cle: c for c in ExtracteurRegles().extraire(pages, attendu)}
        return [self._un(c, regles[c.cle], pages, attendu.code) for c in attendu.champs]

    def _un(self, champ: ChampAttendu, regle: Champ, pages: Sequence[Page], type_: str) -> Champ:
        if champ.manuscrit or champ.sur_image or not self._modele.carte.connait(type_, champ.cle):
            return regle
        trouve = self._chercher(champ, pages, type_)
        if trouve is None:
            return regle
        if regle.valeur is None:
            return trouve
        if regle.valeur == trouve.valeur:
            score = max(regle.score or 0, trouve.score or 0)
            return regle.model_copy(update={"score": regle.score if regle.raison else score})
        sur = max(regle, trouve, key=lambda c: c.score or 0)
        return sur.model_copy(
            update={"score": min(sur.score or 0, _DOUTE), "raison": sur.raison or DESACCORD}
        )

    def _chercher(self, champ: ChampAttendu, pages: Sequence[Page], type_: str) -> Champ | None:
        etiquettes = self._modele.carte.etiquettes
        suite = f"{type_}/{champ.cle}"
        colonnes = [etiquettes.index(f"{tete}-{suite}") for tete in "BI"]
        autres = [
            i for i, e in enumerate(etiquettes) if e != RIEN and not e[2:].startswith(f"{type_}/")
        ]
        candidats = []
        lecture = self._modele.lire(pages)
        for page in pages:
            notes = lecture.mots[page.numero].copy()
            # Le type est déjà choisi : les champs des autres types ne comptent pas.
            notes[:, autres] = 0
            for mots, score in _groupes(page.mots, notes, *colonnes):
                texte = " ".join(m.texte for m in mots)
                valeur, raison = convertir(champ, texte, page.langue)
                if valeur is not None:
                    candidats.append((score, texte, valeur, raison, mots))
        if not candidats:
            return None
        score, texte, valeur, raison, mots = max(candidats, key=lambda c: c[0])
        score = min([score, *(m.score for m in mots if m.score is not None)])
        return Champ(
            cle=champ.cle,
            texte_lu=texte,
            valeur=valeur,
            origine="recuperation",
            mots=[m.id for m in mots],
            modele=self.nom,
            score=round(min(score, _DOUTE) if raison else score, 4),
            raison=raison,
        )


def _groupes(
    mots: Sequence[Mot], notes: Notes, debut: int, suite: int
) -> list[tuple[list[Mot], float]]:
    """Mots qui se suivent avec l'étiquette du champ. Le mot le moins sûr donne le score."""
    groupes: list[tuple[list[Mot], float]] = []
    ouvert = False
    for mot, ligne in zip(mots, notes, strict=True):
        gagnante = int(ligne.argmax()) if ligne.any() else -1
        if gagnante not in (debut, suite):
            ouvert = False
            continue
        note = float(ligne[debut] + ligne[suite])
        if ouvert and gagnante == suite:
            groupes[-1] = ([*groupes[-1][0], mot], min(groupes[-1][1], note))
        else:
            groupes.append(([mot], note))
        ouvert = True
    return groupes
