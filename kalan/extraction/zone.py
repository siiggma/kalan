"""Zone de recherche d'un champ : les pages et la partie de page réglées par la personne."""

from collections.abc import Sequence

from kalan.extraction import reperes
from kalan.modeles import Mot, Page, Position
from kalan.texte import Ligne
from kalan.types import ChampAttendu, Exclusion, TableauAttendu


def pages_voulues(pages: Sequence[Page], voulu: ChampAttendu | TableauAttendu) -> Sequence[Page]:
    match voulu.page:
        case "premiere":
            return pages[:1]
        case "derniere":
            return pages[-1:]
        case "plage":
            return pages[voulu.page_debut - 1 : voulu.page_fin]
        case "toutes":
            return pages


def dedans(mot: Mot, zone: Position) -> bool:
    """Le milieu du mot compte : un cadre tracé à la main coupe souvent un bord."""
    x = (mot.position[0] + mot.position[2]) / 2
    y = (mot.position[1] + mot.position[3]) / 2
    return zone[0] <= x <= zone[2] and zone[1] <= y <= zone[3]


def dans_la_zone(mots: Sequence[Mot], zone: Position | None) -> bool:
    """Le milieu de la valeur entière compte : elle peut être plus longue que sur l'exemple."""
    if zone is None:
        return True
    return dedans(mots[0].model_copy(update={"position": reperes.boite(mots)}), zone)


def exclue(page: Page, mots: Sequence[Mot], champ: ChampAttendu) -> bool:
    return bool(mots) and any(dedans_exclusion(page, mots, x) for x in champ.exclusions)


def dedans_exclusion(page: Page, mots: Sequence[Mot], exclusion: Exclusion) -> bool:
    if exclusion.ancre is None:
        return dans_la_zone(mots, exclusion.zone)
    ici = reperes.deplacer(exclusion.zone, exclusion.ancre, page)
    return ici is not None and dans_la_zone(mots, ici)


def restreindre(ligne: Ligne, debut: int, fin: int, zone: Position | None) -> tuple[int, int]:
    """Partie de la ligne qui est dans la zone. Vide si aucun mot n'y est."""
    if zone is None:
        return debut, fin
    places = [i for i in range(debut, fin) if (m := ligne.porteurs[i]) and dedans(m, zone)]
    return (places[0], places[-1] + 1) if places else (fin, fin)


def permise(pages: Sequence[Page], page: Page, mots: Sequence[Mot], champ: ChampAttendu) -> bool:
    """Une valeur trouvée sans libellé doit aussi respecter la zone et les repères."""
    if all(p.numero != page.numero for p in pages_voulues(pages, champ)):
        return False
    if exclue(page, mots, champ) or not dans_la_zone(mots, reperes.zone_sur(page, champ)):
        return False
    return not champ.reperes or reperes.noter(page, mots, champ) >= 1
