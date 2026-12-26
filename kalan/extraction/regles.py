"""Extraction par libellés : la valeur est à droite du libellé, ou juste en dessous.

Les scores sont des ordres de grandeur choisis à la main. Ils seront ajustés avec le jeu de test.
"""

import re
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, replace

import regex

from kalan.extraction import dates
from kalan.extraction.conversion import DELAI, convertir
from kalan.extraction.zone import dedans, pages_du_champ, restreindre
from kalan.manuscrit import A_LIRE
from kalan.modeles import Champ, Mot, Page
from kalan.texte import Ligne, assembler, lignes, ressemble, simplifier
from kalan.types import ChampAttendu, TypeAttendu
from kalan.valeurs import GenreChamp

_A_DROITE, _EN_DESSOUS = 0.95, 0.85
_TITRE = 0.92
"""En dessous d'un libellé seul dans sa case, comme « Facturé à », et aligné avec lui."""
_AILLEURS = 0.95
"""À gauche ou au-dessus : la personne a réglé cette place elle-même."""
_DANS_LA_ZONE = 0.85
_LIBELLE_MAL_LU = 0.8
_DOUTE = 0.5
PLUSIEURS = "Plusieurs valeurs possibles dans le document"
SANS_LIBELLE = "Libellé introuvable : valeur lue dans la zone, à confirmer"
_LIGNES_VOISINES = 2

MOTIFS = {
    GenreChamp.NUMERO: r"[^\W_](?:[\w/.\-]*[^\W_])?",
    # Un taux comme « 18 % » n'est pas un montant, ni le jour d'une date comme « 24/12/2026 ».
    GenreChamp.MONTANT: r"(?<![\w.,/])[+-]?"
    # « 1187 700 » ou « 10 442740 » : l'OCR a perdu une espace. Le nombre est pris en entier.
    r"(?:(?=[ \d]*\d{4})\d{1,6}(?:[ \u202f\u00a0]\d{3,6})+(?:[.,]\d{1,2})?(?!\d| \d)"
    r"|\d{1,3}(?:[ .,\u202f\u00a0']\d{3})+(?:[.,]\d{1,2})?|\d+(?:[.,]\d{1,3})?)"
    r"(?![\w/]|[.,]\d| ?%)",
    GenreChamp.OUI_NON: r"(?<!\w)(?:oui|non|yes|no)(?!\w)",
}
_MONNAIE = re.compile(r"[€$£]|(?<![^\W\d_])(?:F ?CFA|XOF|XAF|EUR|USD)(?!\w)", re.I)
# « N°12 », et « Pièce:A12 » quand le libellé est collé au numéro.
_PREFIXE = re.compile(r"^(?:[^\W\d_]+\s*:\s*)?(?:n[°ºo]\s*)*(?=\w*\d)", re.I)
_ARTICLE = re.compile(r"\bart(?:icle)?\s*[.:]?\s*$")
_AUTRES_DATES = {
    *"echeance limite paiement livraison commande due delivery order expiration".split(),
    *"reglement prestation naissance".split(),
}
_IDENTIFIANTS = {*"identifiant id numero no n code reference ref matricule".split()}
_MOTS_AVANT = 3
# « N° : » et « Total TTC (FCFA) » : le signe et la précision ne font pas partie de la valeur.
_LIAISON = re.compile(r"(?:[\s:=.–—_*°º]|-(?!\d)|\([^()\d\t]*\))*")
# « TVA (20%) » et « TVA 20 % » : le taux précise le libellé d'un montant.
_TAUX = re.compile(r"\(? ?\d{1,3}(?:[.,]\d{1,2})? ?% ?\)?")
_FIN_DE_TAUX = re.compile(r" ?% ?\)?")
_ESPACE_PERDUE = re.compile(r"\d{4}.*[ \u202f\u00a0]\d|\d[ \u202f\u00a0].*\d{4}")
ESPACE_PERDUE = "Une espace manque dans ce montant, à confirmer"
_ARTICLES = {*"au aux du des de le la les sur par selon".split()}
"""« Le fournisseur » annonce une signature, et « conforme au bon de commande » est une phrase."""


@dataclass(frozen=True)
class Libelle:
    ligne: int
    debut: int
    fin: int
    champ: str
    rang: int
    exact: bool


@dataclass(frozen=True)
class _Candidat:
    texte: str
    valeur: str | None
    mots: Sequence[Mot]
    score: float
    rang: int
    raison: str | None = None
    libelle: Sequence[Mot] = ()
    exact: bool = True


class ExtracteurRegles:
    nom = "regles"

    def extraire(self, pages: Sequence[Page], attendu: TypeAttendu) -> list[Champ]:
        trouves, vus = _chercher(pages, attendu)
        return [self._conclure(c, trouves[c.cle], c.cle in vus) for c in attendu.champs]

    def _conclure(self, champ: ChampAttendu, candidats: list[_Candidat], vu: bool) -> Champ:
        raison: str | None
        if not candidats:
            if champ.manuscrit:
                raison = A_LIRE
            elif champ.zone and not vu:
                raison = "Aucune valeur dans la zone de recherche"
            elif not champ.libelles:
                raison = "Aucun libellé n'est réglé pour ce champ"
            else:
                raison = "Aucune valeur près du libellé" if vu else "Libellé introuvable"
            return Champ(
                cle=champ.cle,
                texte_lu=None,
                valeur=None,
                origine="recuperation",
                modele=self.nom,
                raison=raison,
            )
        retenus, meilleur = _meilleur(candidats)
        score = meilleur.score
        raison = meilleur.raison
        if len({c.valeur for c in retenus if c.valeur is not None}) > 1:
            score, raison = min(score, _DOUTE), PLUSIEURS
        return Champ(
            cle=champ.cle,
            texte_lu=meilleur.texte,
            valeur=meilleur.valeur,
            origine="recuperation",
            mots=[m.id for m in meilleur.mots],
            modele=self.nom,
            score=round(score, 4) if meilleur.valeur is not None else 0,
            raison=raison,
        )


def _chercher(
    pages: Sequence[Page], attendu: TypeAttendu
) -> tuple[dict[str, list[_Candidat]], set[str]]:
    """Candidats de chaque champ, et champs dont un libellé est imprimé."""
    lues = [(page, lignes(page)) for page in pages]
    permises = {c.cle: {p.numero for p in pages_du_champ(pages, c)} for c in attendu.champs}
    trouves: dict[str, list[_Candidat]] = {c.cle: [] for c in attendu.champs}
    vus: set[str] = set()
    for page, contenu in lues:
        libelles = list(chercher_libelles(contenu, attendu.champs))
        for libelle in libelles:
            champ = attendu.champ(libelle.champ)
            assert champ is not None
            if page.numero not in permises[champ.cle] or _faux_nom(champ, contenu, libelle):
                continue
            vus.add(champ.cle)
            if champ.manuscrit:
                continue
            if candidat := _lire_valeur(page, contenu, libelle, libelles, champ):
                mots = contenu[libelle.ligne].mots(libelle.debut, libelle.fin)
                trouves[champ.cle].append(replace(candidat, libelle=mots, exact=libelle.exact))
    for champ in attendu.champs:
        if champ.zone and not champ.manuscrit and champ.cle not in vus:
            for page, contenu in lues:
                if page.numero in permises[champ.cle]:
                    trouves[champ.cle] += _lire_zone(page, contenu, champ)
    return trouves, vus


def _meilleur(candidats: Sequence[_Candidat]) -> tuple[list[_Candidat], _Candidat]:
    # « Ciment » ressemble à « Client » : un libellé exact passe avant un libellé mal lu.
    exacts = [c for c in candidats if c.exact and c.valeur is not None]
    candidats = exacts or candidats
    rang = min(c.rang for c in candidats)
    retenus = [c for c in candidats if c.rang == rang]
    return retenus, max(retenus, key=lambda c: (c.valeur is not None, c.score))


def libelles_utiles(pages: Sequence[Page], attendu: TypeAttendu) -> dict[str, list[str]]:
    """Mots du libellé qui a donné la valeur de chaque champ, pour le montrer sur la page."""
    trouves, _ = _chercher(pages, attendu)
    return {
        cle: [m.id for m in _meilleur(candidats)[1].libelle]
        for cle, candidats in trouves.items()
        if candidats
    }


def chercher_libelles(
    contenu: Sequence[Ligne], champs: Sequence[ChampAttendu]
) -> Iterator[Libelle]:
    """Le libellé le plus long gagne : « Date » ne prend pas la place de « Date d'échéance »."""
    for numero, ligne in enumerate(contenu):
        mots = [(m.start(), m.end()) for m in re.finditer(r"[^\W_]+", ligne.simple)]
        possibles = [
            Libelle(numero, debut, fin, champ.cle, rang, exact)
            for champ in champs
            for rang, libelle in enumerate(champ.libelles)
            for debut, fin, exact in _occurrences(ligne.simple, mots, simplifier(libelle))
        ]
        possibles.sort(key=lambda x: (x.debut - x.fin, not x.exact, x.rang))
        pris: list[Libelle] = []
        for possible in possibles:
            if all(possible.fin <= p.debut or possible.debut >= p.fin for p in pris):
                pris.append(possible)
        yield from sorted(pris, key=lambda x: x.debut)


def _occurrences(
    ligne: str, mots: list[tuple[int, int]], libelle: str
) -> Iterator[tuple[int, int, bool]]:
    voulus = re.findall(r"[^\W_]+", libelle)
    if not voulus:
        return
    for i in range(len(mots) - len(voulus) + 1):
        places = mots[i : i + len(voulus)]
        lus = [ligne[a:b] for a, b in places]
        if all(ressemble(a, b) for a, b in zip(lus, voulus, strict=True)):
            yield places[0][0], places[-1][1], lus == voulus


def _lire_valeur(
    page: Page,
    contenu: Sequence[Ligne],
    libelle: Libelle,
    libelles: Sequence[Libelle],
    champ: ChampAttendu,
) -> _Candidat | None:
    facteur = 1.0 if libelle.exact else _LIBELLE_MAL_LU
    if champ.cote == "gauche":
        return _a_gauche(page, contenu, libelle, libelles, champ, _AILLEURS * facteur)
    if champ.cote != "dessous" and champ.cote != "dessus":
        trouve = _a_droite(page, contenu, libelle, libelles, champ, _A_DROITE * facteur)
        if trouve or champ.cote == "droite":
            return trouve
    suite = contenu[libelle.ligne].simple[libelle.fin :].split("\t")[0]
    if _autre_date(champ, suite) or _dans_une_phrase(champ, contenu, libelle):
        return None
    voisine = _ligne_voisine(page, contenu, libelle, libelles, champ, champ.cote == "dessus")
    if voisine is None:
        return None
    score = _AILLEURS if champ.cote == "dessus" else _EN_DESSOUS
    if champ.cote != "dessus" and _est_un_titre(champ, contenu, libelle, voisine):
        score = _TITRE
    return _valeur(
        voisine,
        0,
        len(voisine.texte),
        champ,
        page.langue,
        score * facteur,
        libelle.rang,
    )


def _a_droite(
    page: Page,
    contenu: Sequence[Ligne],
    libelle: Libelle,
    libelles: Sequence[Libelle],
    champ: ChampAttendu,
    score: float,
) -> _Candidat | None:
    ligne = contenu[libelle.ligne]
    suivants = [x.debut for x in libelles if x.ligne == libelle.ligne and x.debut >= libelle.fin]
    fin = min(suivants, default=len(ligne.texte))
    return _valeur(ligne, libelle.fin, fin, champ, page.langue, score, libelle.rang)


def _a_gauche(
    page: Page,
    contenu: Sequence[Ligne],
    libelle: Libelle,
    libelles: Sequence[Libelle],
    champ: ChampAttendu,
    score: float,
) -> _Candidat | None:
    """La valeur la plus proche du libellé, dans la colonne qui le précède."""
    ligne = contenu[libelle.ligne]
    precedents = [x.fin for x in libelles if x.ligne == libelle.ligne and x.fin <= libelle.debut]
    debut = max(precedents, default=0)
    fin = debut + len(ligne.texte[debut : libelle.debut].rstrip(" \t:=.–—-_*"))
    debut = max(debut, ligne.texte.rfind("\t", debut, fin) + 1)
    debut, fin = restreindre(ligne, debut, fin, champ.zone)
    derniere, depuis = None, debut
    while depuis < fin and (place := _reperer(ligne, depuis, fin, champ)):
        derniere, depuis = place, max(place[1], depuis + 1)
    if derniere is None:
        return None
    return _candidat(ligne, derniere, champ, page.langue, score, libelle.rang)


def _lire_zone(page: Page, contenu: Sequence[Ligne], champ: ChampAttendu) -> list[_Candidat]:
    """Sans libellé trouvé, la zone seule donne la valeur. Un libellé manquant laisse un doute."""
    assert champ.zone is not None
    if champ.genre is GenreChamp.TEXTE:
        # Une adresse tient souvent sur plusieurs lignes.
        mots = [m for m in page.mots if dedans(m, champ.zone)]
        lues = [assembler(page.numero, mots, 0.0)] if mots else []
    else:
        lues = list(contenu)
    trouves = []
    for ligne in lues:
        debut, fin = restreindre(ligne, 0, len(ligne.texte), champ.zone)
        while debut < fin and (place := _reperer(ligne, debut, fin, champ)):
            lu = _candidat(ligne, place, champ, page.langue, _DANS_LA_ZONE, 0)
            if champ.libelles:
                lu = replace(lu, score=min(lu.score, _DOUTE), raison=lu.raison or SANS_LIBELLE)
            trouves.append(lu)
            debut = max(place[1], debut + 1)
    return trouves


def _ligne_voisine(
    page: Page,
    contenu: Sequence[Ligne],
    libelle: Libelle,
    libelles: Sequence[Libelle],
    champ: ChampAttendu,
    dessus: bool,
) -> Ligne | None:
    """Mots placés sous le libellé, ou au-dessus, dans la même colonne."""
    porteurs = contenu[libelle.ligne].mots(libelle.debut, libelle.fin)
    if not porteurs:
        return None
    gauche, droite = porteurs[0].position[0], porteurs[-1].position[2]
    haut, bas = min(m.position[1] for m in porteurs), max(m.position[3] for m in porteurs)
    hauteur = max(m.position[3] - m.position[1] for m in porteurs)
    rapport = page.largeur / page.hauteur if page.hauteur else 1.0
    rang = libelle.ligne
    apres = range(rang + 1, min(rang + 1 + _LIGNES_VOISINES, len(contenu)))
    avant = range(rang - 1, max(rang - 1 - _LIGNES_VOISINES, -1), -1)
    for numero in avant if dessus else apres:
        ligne = contenu[numero]
        occupes = {m.id for x in libelles if x.ligne == numero for m in ligne.mots(x.debut, x.fin)}
        groupes = _colonnes(ligne)
        for groupe in groupes:
            debut, fin = groupe[0].position[0], groupe[-1].position[2]
            ecart = haut - groupe[0].position[3] if dessus else groupe[0].position[1] - bas
            proche = ecart <= 2 * hauteur
            chevauche = debut < droite and fin > gauche
            if proche and chevauche and not any(m.id in occupes for m in groupe):
                return assembler(ligne.page, groupe, rapport)
    return None


def _colonnes(ligne: Ligne) -> list[list[Mot]]:
    colonnes, debut = [], 0
    for morceau in ligne.texte.split("\t"):
        if mots := ligne.mots(debut, debut + len(morceau)):
            colonnes.append(mots)
        debut += len(morceau) + 1
    return colonnes


def _valeur(
    ligne: Ligne,
    debut: int,
    fin: int,
    champ: ChampAttendu,
    langue: str | None,
    regle: float,
    rang: int,
) -> _Candidat | None:
    depart, taux = debut, False
    if champ.genre is GenreChamp.MONTANT:
        debut, taux = _passer_le_taux(ligne, debut, fin)
    liaison = _LIAISON.match(ligne.texte, debut, fin)
    debut = liaison.end() if liaison else debut
    separe = "\t" in ligne.texte[depart:debut]
    if taux and separe and len(_montants(ligne, debut, fin)) > 1:
        # « TVA (20%)     1000,00     200,00 » : la base ou la taxe, rien ne le dit ici.
        return None
    # Une valeur ne traverse pas une colonne vide.
    colonne = ligne.texte.find("\t", debut, fin)
    fin = colonne if colonne >= 0 else fin
    debut, fin = restreindre(ligne, debut, fin, champ.zone)
    if debut >= fin:
        return None
    place = _reperer(ligne, debut, fin, champ)
    if place is None or _autre_date(champ, ligne.simple[debut : place[0]]):
        return None
    if separe and champ.genre is GenreChamp.NUMERO and place[0] != debut:
        # « Client        Dossier 42 » : le numéro appartient à l'autre colonne.
        return None
    return _candidat(ligne, place, champ, langue, regle, rang)


def _passer_le_taux(ligne: Ligne, debut: int, fin: int) -> tuple[int, bool]:
    """Fin du taux placé juste après le libellé, et s'il y en a un."""
    if debut and ligne.texte[debut - 1].isdigit():
        # Le libellé réglé est « TVA (20%) » : il s'arrête à son dernier chiffre.
        taux = _FIN_DE_TAUX.match(ligne.texte, debut, fin)
    else:
        liaison = _LIAISON.match(ligne.texte, debut, fin)
        # Un taux dans une autre colonne n'est plus une précision du libellé.
        colle = liaison is not None and "\t" not in liaison[0]
        taux = _TAUX.match(ligne.texte, liaison.end(), fin) if liaison and colle else None
    return (taux.end(), True) if taux else (debut, False)


def _montants(ligne: Ligne, debut: int, fin: int) -> list[str]:
    motif = re.compile(MOTIFS[GenreChamp.MONTANT])
    return [m[0] for m in motif.finditer(ligne.texte, debut, fin)]


def _faux_nom(champ: ChampAttendu, contenu: Sequence[Ligne], libelle: Libelle) -> bool:
    """« Identifiant client : ab123 » et « Client n° 12 » ne donnent pas le nom du client.

    « La facture a été réglée » non plus, même si le libellé « Facturé à » s'y lit sans accents.
    """
    if champ.genre is not GenreChamp.TEXTE:
        return False
    ligne = contenu[libelle.ligne].simple
    avant = re.findall(r"[^\W_]+", ligne[: libelle.debut].rpartition("\t")[2])[-1:]
    if avant and re.match(r" +[^\W\d_]", contenu[libelle.ligne].texte[libelle.fin :]):
        phrase = contenu[libelle.ligne].texte[libelle.fin :].lstrip()
        if phrase[0].islower():
            return True
    apres = re.match(r"[ .]*([^\W\d_]+)[°º. ]", ligne[libelle.fin :])
    mots = {*avant, *([apres[1]] if apres else [])}
    return bool(mots & _IDENTIFIANTS - _mots_connus(champ))


def _dans_une_phrase(champ: ChampAttendu, contenu: Sequence[Ligne], libelle: Libelle) -> bool:
    """La ligne du dessous n'est pas la valeur d'un libellé pris dans une phrase."""
    if champ.genre not in (GenreChamp.TEXTE, GenreChamp.NUMERO):
        return False
    avant = contenu[libelle.ligne].simple[: libelle.debut].rpartition("\t")[2]
    return bool(_ARTICLES & set(re.findall(r"[^\W_]+", avant)[-1:]))


def _est_un_titre(
    champ: ChampAttendu, contenu: Sequence[Ligne], libelle: Libelle, voisine: Ligne
) -> bool:
    if champ.genre is not GenreChamp.TEXTE:
        # Sous « Montant HT », le titre d'une colonne, il y a le montant d'une seule ligne.
        return False
    ligne = contenu[libelle.ligne]
    avant = ligne.simple[: libelle.debut].rpartition("\t")[2]
    apres = ligne.simple[libelle.fin :].partition("\t")[0]
    if not libelle.exact or avant.strip() or apres.strip(" :"):
        return False
    titre, valeur = ligne.mots(libelle.debut, libelle.fin)[0], voisine.mots(0, len(voisine.texte))
    hauteur = titre.position[3] - titre.position[1]
    return bool(valeur) and abs(valeur[0].position[0] - titre.position[0]) <= hauteur


def est_un_identifiant(champ: ChampAttendu, avant: str) -> bool:
    """Vrai si le texte placé juste avant la valeur annonce un identifiant, pas un nom.

    Dans « Client n° 12 Durand », le numéro est déjà passé : « Durand » reste un nom.
    """
    if champ.genre is not GenreChamp.TEXTE:
        return False
    mots = re.findall(r"[^\W_]+", simplifier(avant))
    chiffres = [i for i, mot in enumerate(mots) if any(c.isdigit() for c in mot)]
    proches = mots[chiffres[-1] + 1 if chiffres else 0 :][-_MOTS_AVANT:]
    return bool(set(proches) & _IDENTIFIANTS - _mots_connus(champ))


def _mots_connus(champ: ChampAttendu) -> set[str]:
    nommes = " ".join((champ.cle, champ.nom, *champ.libelles))
    return set(re.findall(r"[^\W_]+", simplifier(nommes)))


def _autre_date(champ: ChampAttendu, avant: str) -> bool:
    """« Date limite de paiement : 15/03/2027 » n'est pas la date de la facture."""
    if champ.genre is not GenreChamp.DATE:
        return False
    return bool(_AUTRES_DATES & set(re.findall(r"[^\W_]+", avant)) - _mots_connus(champ))


def _candidat(
    ligne: Ligne,
    place: tuple[int, int],
    champ: ChampAttendu,
    langue: str | None,
    regle: float,
    rang: int,
) -> _Candidat:
    texte = ligne.texte[place[0] : place[1]]
    mots = ligne.mots(*place)
    score = min([regle, *(m.score for m in mots if m.score is not None)])
    valeur, raison = convertir(champ, texte, langue)
    if champ.genre is GenreChamp.MONTANT and _ESPACE_PERDUE.search(texte):
        raison = raison or ESPACE_PERDUE
    if valeur is None:
        return _Candidat(texte, None, mots, 0, rang, raison)
    return _Candidat(texte, valeur, mots, min(score, _DOUTE) if raison else score, rang, raison)


def est_monnaie(texte: str) -> bool:
    return _MONNAIE.fullmatch(texte) is not None


def isoler(genre: GenreChamp, texte: str) -> str:
    """Retire la monnaie d'un montant, et le « n° » collé à un numéro."""
    if genre is GenreChamp.NUMERO:
        return _PREFIXE.sub("", texte)
    if genre is GenreChamp.MONTANT:
        trouves = re.findall(MOTIFS[genre], _MONNAIE.sub(" ", texte))
        # Deux montants dans la même zone : une personne choisit.
        return trouves[0] if len(trouves) == 1 else texte
    return texte


def _reperer(ligne: Ligne, debut: int, fin: int, champ: ChampAttendu) -> tuple[int, int] | None:
    """Place de la valeur dans la ligne. Les espaces autour n'en font pas partie."""
    if champ.genre is GenreChamp.DATE:
        return dates.reperer(ligne.simple, debut, fin)
    if champ.genre is GenreChamp.LISTE:
        for option in sorted(champ.options, key=len, reverse=True):
            motif = rf"(?<!\w){re.escape(simplifier(option))}(?!\w)"
            if trouve := re.compile(motif).search(ligne.simple, debut, fin):
                return trouve.span()
        return None
    if champ.genre is GenreChamp.OUI_NON:
        lus = list(re.compile(MOTIFS[champ.genre]).finditer(ligne.simple, debut, fin))
        # « Oui  Non » avec des cases à cocher : le texte ne dit pas laquelle est cochée.
        return lus[0].span() if len(lus) == 1 else None
    if champ.forme and champ.genre in (GenreChamp.NUMERO, GenreChamp.TEXTE):
        motif = champ.forme.removeprefix("^").removesuffix("$")
        try:
            forme = regex.search(
                rf"(?<!\w)(?:{motif})(?!\w)", ligne.texte, pos=debut, endpos=fin, timeout=DELAI
            )
        except (TimeoutError, regex.error):
            return None
        if forme:
            debut, fin = forme.span()
            return debut, fin
    if champ.genre is GenreChamp.TEXTE:
        texte = ligne.texte[debut:fin].rstrip(" ;,|")
        if texte.endswith(":"):
            # « Facturé à        Facture N° : » : c'est le libellé d'une autre case.
            return None
        return (debut, debut + len(texte)) if texte else None
    for trouve in re.compile(MOTIFS[champ.genre]).finditer(ligne.texte, debut, fin):
        # Un numéro contient au moins un chiffre : « client » n'en est pas un.
        if any(c.isdigit() for c in trouve[0]) and not (
            # « TVA non applicable, art. 293 B » ne donne pas de montant.
            champ.genre is GenreChamp.MONTANT and _ARTICLE.search(ligne.simple[: trouve.start()])
        ):
            return trouve.span()
    return None
