"""Zone de recherche d'un champ : les pages et la partie de page réglées par la personne."""

from collections.abc import Sequence

from kalan.modeles import Mot, Page, Position
from kalan.texte import Ligne
from kalan.types import ChampAttendu


def pages_du_champ(pages: Sequence[Page], champ: ChampAttendu) -> Sequence[Page]:
    if champ.page == "premiere":
        return pages[:1]
    return pages[-1:] if champ.page == "derniere" else pages


def dedans(mot: Mot, zone: Position) -> bool:
    """Le milieu du mot compte : un cadre tracé à la main coupe souvent un bord."""
    x = (mot.position[0] + mot.position[2]) / 2
    y = (mot.position[1] + mot.position[3]) / 2
    return zone[0] <= x <= zone[2] and zone[1] <= y <= zone[3]


def restreindre(ligne: Ligne, debut: int, fin: int, zone: Position | None) -> tuple[int, int]:
    """Partie de la ligne qui est dans la zone. Vide si aucun mot n'y est."""
    if zone is None:
        return debut, fin
    places = [i for i in range(debut, fin) if (m := ligne.porteurs[i]) and dedans(m, zone)]
    return (places[0], places[-1] + 1) if places else (fin, fin)


def permise(pages: Sequence[Page], page: Page, mots: Sequence[Mot], champ: ChampAttendu) -> bool:
    """Une valeur trouvée sans libellé doit aussi respecter la zone."""
    if all(p.numero != page.numero for p in pages_du_champ(pages, champ)):
        return False
    return champ.zone is None or all(dedans(m, champ.zone) for m in mots)
