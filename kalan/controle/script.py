"""Scripts JavaScript, exécutés dans un processus à part.

V8 n'offre ni fichiers, ni réseau. Le processus à part ajoute une garantie : un script qui
bloque ou épuise la mémoire est arrêté sans toucher à Kalan.
"""

import json
import os
import subprocess
import sys
from collections.abc import Mapping, Sequence
from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from kalan.types import Script

DELAI = 1.0
"""Secondes accordées à un script."""
MEMOIRE = 64 * 1024**2
_DEMARRAGE = 15.0
_REPONSE_MAX = 100_000


class Reponse(BaseModel):
    """Ce qu'un script a le droit de renvoyer."""

    model_config = ConfigDict(extra="ignore", strict=True)

    ok: bool
    message: Annotated[str, Field(max_length=1000)] | None = None
    gravite: Literal["bloquant", "avertissement"] | None = None
    valeurs: dict[str, Annotated[str, Field(max_length=2000)]] = {}
    panne: bool = False
    """Le script lui-même est en cause : il s'est arrêté ou a mal répondu."""


def executer(scripts: Sequence[Script], valeurs: Mapping[str, str]) -> list[Reponse]:
    """Une réponse par script, dans l'ordre. Un script en panne donne un échec bloquant."""
    demande = {"scripts": [s.code for s in scripts], "champs": dict(valeurs)}
    lignes = lancer(demande, len(scripts)).splitlines()
    return [_lire(s, lignes[i] if i < len(lignes) else "") for i, s in enumerate(scripts)]


def lancer(demande: Mapping[str, Any], nombre: int) -> str:
    """Une ligne de réponse par script, écrite dès qu'il a fini."""
    limites = {"delai": DELAI, "memoire": MEMOIRE, "reponse_max": _REPONSE_MAX}
    return _lancer(json.dumps({**demande, **limites}), _DEMARRAGE + DELAI * nombre)


def _lancer(demande: str, delai: float) -> str:
    # Windows a besoin de SystemRoot pour démarrer un programme. Rien d'autre n'est transmis.
    environnement = {k: v for k, v in os.environ.items() if k.upper() == "SYSTEMROOT"}
    with subprocess.Popen(
        [sys.executable, "-I", "-X", "utf8", "-m", "kalan.controle.bac"],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        env=environnement,
        encoding="utf-8",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    ) as processus:
        try:
            return processus.communicate(demande, timeout=delai)[0]
        except subprocess.TimeoutExpired:
            processus.kill()
            # Les réponses déjà écrites restent bonnes.
            return processus.communicate()[0]


def _lire(script: Script, ligne: str) -> Reponse:
    def echec(message: str) -> Reponse:
        texte = f"Le contrôle « {script.nom} » {message}"
        return Reponse(ok=False, message=texte[:1000], gravite="bloquant", panne=True)

    try:
        brute = json.loads(ligne)
    except ValueError:
        return echec("a été arrêté")
    if "erreur" in brute:
        return echec(str(brute["erreur"]))
    try:
        return Reponse.model_validate(brute["reponse"]).model_copy(update={"panne": False})
    except ValidationError:
        return echec("ne renvoie pas un résultat valable")
