"""Processus isolé qui exécute les scripts. Une ligne de réponse par script."""

import json
import os
import sys
from typing import Any

from py_mini_racer import (
    JSEvalException,
    JSOOMException,
    JSParseException,
    JSTimeoutException,
    MiniRacer,
)

# Un montant est un texte : JavaScript arrondirait un nombre à virgule.
_OUTILS = """
'use strict';
const montant = (() => {
  const lire = (texte) => {
    const m = /^([+-]?)(\\d+)(?:\\.(\\d+))?$/.exec(String(texte));
    if (!m) throw new Error(`« ${texte} » n'est pas un montant`);
    const d = m[3] ?? '';
    return { n: BigInt(m[1] + m[2] + d), d: d.length };
  };
  const aligner = (a, b) => {
    const [x, y] = [lire(a), lire(b)];
    const d = Math.max(x.d, y.d);
    return [x.n * 10n ** BigInt(d - x.d), y.n * 10n ** BigInt(d - y.d), d];
  };
  const ecrire = (n, d) => {
    const s = (n < 0n ? -n : n).toString().padStart(d + 1, '0');
    const entier = s.slice(0, s.length - d);
    return (n < 0n ? '-' : '') + entier + (d ? '.' + s.slice(s.length - d) : '');
  };
  return Object.freeze({
    plus: (a, b) => { const [x, y, d] = aligner(a, b); return ecrire(x + y, d); },
    moins: (a, b) => { const [x, y, d] = aligner(a, b); return ecrire(x - y, d); },
    fois: (a, b) => { const [x, y] = [lire(a), lire(b)]; return ecrire(x.n * y.n, x.d + y.d); },
    comparer: (a, b) => { const [x, y] = aligner(a, b); return x < y ? -1 : x > y ? 1 : 0; },
  });
})();
"""


def _executer(code: str, demande: dict[str, Any]) -> dict[str, Any]:
    moteur = MiniRacer()
    limites = {"timeout_sec": demande["delai"], "max_memory": demande["memoire"]}
    try:
        moteur.eval(_OUTILS)
        moteur.eval(code, **limites)
        # Le JSON est aussi une valeur JavaScript : rien n'est collé dans du code à la main.
        champs = json.dumps(demande["champs"])
        texte = moteur.eval(f"JSON.stringify(valider({{ champs: {champs} }}))", **limites)
    except JSTimeoutException:
        return {"erreur": "a dépassé le temps permis"}
    except JSOOMException:
        return {"erreur": "a dépassé la mémoire permise"}
    except JSParseException as erreur:
        return {"erreur": f"est mal écrit : {_premiere(erreur)}"}
    except JSEvalException as erreur:
        return {"erreur": f"s'est arrêté sur une erreur : {_premiere(erreur)}"}
    if not isinstance(texte, str) or len(texte) > demande["reponse_max"]:
        return {"erreur": "ne renvoie pas un résultat valable"}
    return {"reponse": json.loads(texte)}


def _premiere(erreur: Exception) -> str:
    lignes = [x.strip() for x in str(erreur).splitlines() if x.strip()]
    return (lignes[0] if lignes else "erreur inconnue")[:300]


def principal() -> None:
    demande = json.load(sys.stdin)
    for code in demande["scripts"]:
        try:
            reponse = _executer(code, demande)
        except Exception as erreur:
            reponse = {"erreur": f"n'a pas pu être exécuté ({type(erreur).__name__})"}
        print(json.dumps(reponse), flush=True)
    # V8 peut rester bloqué à la fermeture après un manque de mémoire.
    os._exit(0)


if __name__ == "__main__":
    principal()
