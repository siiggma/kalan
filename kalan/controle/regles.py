"""Contrôles sans code. Une valeur vide n'est contrôlée que par la présence."""

from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal

import regex

from kalan.controle import script
from kalan.modeles import Controle
from kalan.texte import simplifier
from kalan.types import (
    Calcul,
    CalculLigne,
    ChampAttendu,
    Comparaison,
    Doublon,
    Forme,
    Liste,
    Plage,
    Regle,
    Script,
    SommeColonne,
    TypeAttendu,
)
from kalan.valeurs import GenreChamp, ValeurRefusee, normaliser

Valeurs = Mapping[str, str]


@dataclass(frozen=True)
class Contexte:
    """Ce que seule l'application sait, car il faut voir d'autres documents."""

    dossier: Mapping[str, Collection[str]] = field(default_factory=dict)
    """Valeurs du même champ dans les autres documents du dossier."""
    doublons: Collection[str] = ()
    """Champs dont la valeur existe déjà dans un document d'un autre dossier."""
    tableaux: Mapping[str, Sequence[Mapping[str, str]]] = field(default_factory=dict)
    """Lignes de chaque tableau réglé, avec la valeur de chaque colonne."""


@dataclass(frozen=True)
class Bilan:
    controles: list[Controle]
    modifies: dict[str, str]
    """Valeurs changées par un script, déjà normalisées."""


def controler(attendu: TypeAttendu, valeurs: Valeurs, contexte: Contexte | None = None) -> Bilan:
    contexte = contexte or Contexte()
    modifies: dict[str, str] = {}
    refus: list[Controle] = []
    scripts = [r for r in attendu.controles if isinstance(r, Script)]
    if scripts:
        for regle, reponse in zip(scripts, script.executer(scripts, valeurs), strict=True):
            refus += _du_script(attendu, regle, reponse, modifies)
    # Les contrôles simples passent en dernier : ils voient aussi ce qu'un script a changé.
    finales = {**valeurs, **modifies}
    simples = [
        Controle(champs=[c.cle], gravite="bloquant", message=f"{c.nom} : valeur obligatoire")
        for c in attendu.champs
        if c.obligatoire and not finales.get(c.cle)
    ]
    simples += [
        Controle(champs=[t.cle], gravite="bloquant", message=f"{t.nom} : aucune ligne lue")
        for t in attendu.tableaux
        if t.obligatoire and not contexte.tableaux.get(t.cle)
    ]
    for regle_simple in attendu.controles:
        simples += _simple(attendu, regle_simple, finales, contexte)
    return Bilan(simples + refus, modifies)


def _simple(
    attendu: TypeAttendu, regle: Regle, valeurs: Valeurs, contexte: Contexte
) -> list[Controle]:
    noms = {c.cle: c.nom for c in attendu.champs} | {t.cle: t.nom for t in attendu.tableaux}
    champs: Sequence[str] = []
    message = None
    match regle:
        case Forme(champ=cle):
            champs, message = [cle], _forme(regle, valeurs.get(cle, ""))
        case Liste(champ=cle):
            valeur = valeurs.get(cle, "")
            connues = {simplifier(v) for v in regle.valeurs}
            champs = [cle]
            if valeur and simplifier(valeur) not in connues:
                message = "la valeur n'est pas dans la liste"
        case Plage(champ=cle):
            champs = [cle, regle.apres] if regle.apres else [cle]
            message = _plage(attendu.champ(cle), regle, valeurs, noms)
        case Calcul():
            champs = [*regle.plus, *regle.moins, regle.total]
            message = _calcul(regle, valeurs)
        case Comparaison(champ=cle):
            champs = [cle]
            autres = {v for v in contexte.dossier.get(cle, ()) if v}
            if valeurs.get(cle) and autres - {valeurs[cle]}:
                message = "la valeur change d'un document à l'autre du dossier"
        case CalculLigne():
            return _calcul_ligne(attendu, regle, contexte)
        case SommeColonne():
            champs = [regle.tableau, regle.total]
            message = _somme(regle, valeurs, contexte)
        case Doublon(champ=cle):
            champs = [cle]
            if valeurs.get(cle) and cle in contexte.doublons:
                message = "cette valeur existe déjà dans un autre document"
    if message is None:
        return []
    nom = ", ".join(noms.get(c, c) for c in champs[-1:] or champs)
    if len(champs) == 1 or isinstance(regle, Plage):
        nom = noms.get(champs[0], champs[0])
    return [
        Controle(
            champs=list(champs),
            gravite=regle.gravite,
            message=regle.message or f"{nom} : {message}",
        )
    ]


def _forme(regle: Forme, valeur: str) -> str | None:
    if not valeur:
        return None
    try:
        bonne = regex.fullmatch(regle.motif, valeur, timeout=0.5)
    except TimeoutError:
        return "le contrôle de la forme a pris trop de temps"
    return None if bonne else "la valeur n'a pas la forme attendue"


def _plage(
    champ: ChampAttendu | None, regle: Plage, valeurs: Valeurs, noms: Mapping[str, str]
) -> str | None:
    if champ is None or not valeurs.get(champ.cle):
        return None
    valeur = _comparable(champ.genre, valeurs[champ.cle])
    if valeur is None:
        return "la valeur ne peut pas être comparée"
    for borne, sens, texte in ((regle.mini, 1, "inférieure"), (regle.maxi, -1, "supérieure")):
        if borne:
            limite = _comparable(champ.genre, borne)
            if limite is None:
                return "la limite réglée n'est pas valable"
            if (valeur - limite) * sens < 0:
                return f"la valeur est {texte} à {borne}"
    if regle.apres and valeurs.get(regle.apres):
        autre = _comparable(champ.genre, valeurs[regle.apres])
        if autre is None or valeur <= autre:
            return f"la valeur doit suivre « {noms.get(regle.apres, regle.apres)} »"
    return None


def _comparable(genre: GenreChamp, valeur: str) -> Decimal | None:
    """Un nombre exact, ou le rang du jour pour une date."""
    try:
        if genre is GenreChamp.DATE:
            return Decimal(date.fromisoformat(normaliser(genre, valeur)).toordinal())
        return Decimal(normaliser(GenreChamp.MONTANT, valeur))
    except ValeurRefusee:
        return None


def _calcul(regle: Calcul, valeurs: Valeurs) -> str | None:
    if not all(valeurs.get(c) for c in (*regle.plus, *regle.moins, regle.total)):
        return None

    def somme(cles: Sequence[str]) -> Decimal:
        return sum((Decimal(normaliser(GenreChamp.MONTANT, valeurs[c])) for c in cles), Decimal(0))

    try:
        ecart = somme(regle.plus) - somme(regle.moins) - somme([regle.total])
    except ValeurRefusee:
        return "un montant du calcul n'est pas un nombre"
    return None if abs(ecart) <= regle.tolerance else f"le calcul donne un écart de {ecart:f}"


def _calcul_ligne(attendu: TypeAttendu, regle: CalculLigne, contexte: Contexte) -> list[Controle]:
    """Une ligne incomplète n'est pas contrôlée."""
    tableau = attendu.tableau(regle.tableau)
    nom = tableau.nom if tableau else regle.tableau
    refus = []
    for rang, ligne in enumerate(contexte.tableaux.get(regle.tableau, ()), 1):
        if not all(ligne.get(c) for c in (*regle.facteurs, regle.total)):
            continue
        try:
            produit = Decimal(1)
            for facteur in regle.facteurs:
                produit *= Decimal(normaliser(GenreChamp.MONTANT, ligne[facteur]))
            ecart = produit - Decimal(normaliser(GenreChamp.MONTANT, ligne[regle.total]))
        except ValeurRefusee:
            message = "une valeur du calcul n'est pas un nombre"
        else:
            if abs(ecart) <= regle.tolerance:
                continue
            message = f"le calcul donne un écart de {ecart.normalize():f}"
        texte = f"{nom}, ligne {rang} : {regle.message or message}"
        refus.append(Controle(champs=[regle.tableau], gravite=regle.gravite, message=texte))
    return refus


def _somme(regle: SommeColonne, valeurs: Valeurs, contexte: Contexte) -> str | None:
    lignes = contexte.tableaux.get(regle.tableau, ())
    montants = [ligne[regle.colonne] for ligne in lignes if ligne.get(regle.colonne)]
    if not montants or not valeurs.get(regle.total):
        return None
    try:
        somme = sum((Decimal(normaliser(GenreChamp.MONTANT, m)) for m in montants), Decimal(0))
        ecart = somme - Decimal(normaliser(GenreChamp.MONTANT, valeurs[regle.total]))
    except ValeurRefusee:
        return "une valeur de la colonne n'est pas un nombre"
    if abs(ecart) <= regle.tolerance:
        return None
    return f"la somme des lignes donne un écart de {ecart.normalize():f}"


def prouves(attendu: TypeAttendu, valeurs: Valeurs, proposes: Collection[str] = ()) -> set[str]:
    """Montants confirmés par un calcul juste, comme HT + TVA = TTC.

    Une erreur de lecture donnerait un écart. Un terme nul ne prouve rien : HT + 0 = TTC est
    vrai aussi quand le même montant est lu deux fois.

    `proposes` : champs trouvés sans libellé. La somme reste juste si deux d'entre eux sont
    inversés, donc elle ne les confirme pas.
    """
    trouves: set[str] = set()
    for regle in attendu.controles:
        if not isinstance(regle, Calcul):
            continue
        cles = [*regle.plus, *regle.moins, regle.total]
        if len(set(cles)) < 3 or not all(valeurs.get(c) for c in cles):
            continue
        if _calcul(regle.model_copy(update={"tolerance": Decimal("0.01")}), valeurs):
            continue
        if all(Decimal(normaliser(GenreChamp.MONTANT, valeurs[c])) for c in cles):
            termes = {*regle.plus, *regle.moins}
            douteux = termes & set(proposes)
            trouves |= set(cles) - (douteux if len(douteux) > 1 else set())
    return trouves


def _du_script(
    attendu: TypeAttendu, regle: Script, reponse: script.Reponse, modifies: dict[str, str]
) -> list[Controle]:
    refus = []
    champs = [regle.champ] if regle.champ else []
    if not reponse.ok:
        message = regle.message or reponse.message or f"Le contrôle « {regle.nom} » a échoué"
        gravite = reponse.gravite or regle.gravite
        refus.append(Controle(champs=champs, gravite=gravite, message=message))
    for cle, valeur in reponse.valeurs.items():
        champ = attendu.champ(cle)
        probleme = None
        if champ is None or cle not in regle.modifiables:
            probleme = f"n'a pas le droit de modifier « {cle} »"
        else:
            try:
                modifies[cle] = normaliser(champ.genre, valeur, champ.options)
            except ValeurRefusee as erreur:
                probleme = f"donne une mauvaise valeur à « {champ.nom} » ({erreur})"
        if probleme:
            message = f"Le contrôle « {regle.nom} » {probleme}"
            refus.append(Controle(champs=champs, gravite="bloquant", message=message))
    return refus
