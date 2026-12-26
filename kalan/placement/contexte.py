"""Compare ce qui est imprimé autour de deux places (plus proches voisins, poids TF-IDF).

Un mot rare autour d'une valeur, comme « échéance », dit plus sur elle qu'un mot répété partout.
"""

import math
from collections import Counter
from collections.abc import Mapping, Sequence

from kalan.placement.feuille import Feuille, Place

_LARGEUR = 0.35
_HAUTEUR = 0.08
_PORTEE = 0.03
"""En largeurs de page. À cette distance, un mot compte deux fois moins."""

Vecteur = Mapping[str, float]


def entourer(feuille: Feuille, place: Place) -> Vecteur:
    """Les mots proches, avec leur côté : « gauche total », « dessus date »."""
    mots: dict[str, float] = {}
    for m in feuille.morceaux:
        if m.page != place.page or set(place.mots) & set(m.mots):
            continue
        dy = m.y - place.y
        if abs(dy) > _HAUTEUR:
            continue
        gauche, droite = place.x0 - m.x1, m.x0 - place.x1
        if abs(dy) < 0.6 * max(m.hauteur, place.hauteur):
            cote, distance = ("gauche", gauche) if gauche > droite else ("droite", droite)
        else:
            cote = "dessus" if dy < 0 else "dessous"
            distance = math.hypot(dy, max(0.0, gauche, droite))
        if distance > _LARGEUR:
            continue
        poids = _PORTEE / (_PORTEE + max(0.0, distance))
        for mot in m.texte.split():
            net = "".join(c for c in mot.casefold() if c.isalpha())
            if len(net) >= 2:
                cle = f"{cote} {net}"
                mots[cle] = max(mots.get(cle, 0.0), poids)
    return mots


def comparer(vus: Sequence[Vecteur], montres: Sequence[Vecteur]) -> list[float]:
    """De 0 à 1 pour chaque contexte vu : sa ressemblance avec les contextes montrés."""
    presents = Counter(mot for v in vus for mot in v)
    total = len(vus)

    def peser(vecteur: Vecteur) -> dict[str, float]:
        poids = {m: x * (1 + math.log((1 + total) / (1 + presents[m]))) for m, x in vecteur.items()}
        norme = math.sqrt(sum(x * x for x in poids.values())) or 1.0
        return {m: x / norme for m, x in poids.items()}

    attendus = [peser(v) for v in montres]
    notes = []
    for vecteur in map(peser, vus):
        cosinus = (sum(x * a.get(m, 0.0) for m, x in vecteur.items()) for a in attendus)
        notes.append(sum(cosinus) / max(1, len(attendus)))
    return notes
