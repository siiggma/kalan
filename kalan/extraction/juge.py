"""Applique les scripts de recherche aux réponses trouvées dans un document."""

from collections.abc import Mapping, Sequence
from dataclasses import replace
from typing import Any

from kalan.extraction import reperes, script
from kalan.extraction.candidat import DOUTE, Candidat, Lues
from kalan.modeles import Champ, Page
from kalan.texte import lignes
from kalan.types import ChampAttendu, TypeAttendu


class Juge:
    """Scripts de recherche des champs, sur un document."""

    def __init__(self, lues: Lues, champs: Sequence[ChampAttendu]) -> None:
        self._champs = {c.cle: c for c in champs if c.script and not c.manuscrit}
        self._lues = lues
        if not self._champs:
            return
        self._lignes = {m.id: x.texte for _, ligne in lues for x in ligne for m in x.porteurs if m}
        self._reperes = {
            (cle, page.numero): {
                r.nom: ici[0]
                for r in c.reperes
                if r.nom and (ici := reperes.places(page, r, c.exactitude))
            }
            for cle, c in self._champs.items()
            for page, _ in lues
        }
        self._prets: dict[tuple[str, int], script.Preparation] = {}
        self._pannes: dict[str, str] = {}
        self._preparer()

    def _page(self, page: Page) -> dict[str, Any]:
        return {
            "numero": page.numero,
            "pages": len(self._lues),
            "largeur": page.largeur,
            "hauteur": page.hauteur,
        }

    def _preparer(self) -> None:
        taches = [
            script.Tache(
                "preparer",
                c.script,
                [
                    {
                        "reperes": self._reperes[cle, page.numero],
                        "page": self._page(page),
                        "lignes": [x.texte for x in contenu],
                    }
                    for page, contenu in self._lues
                ],
            )
            for cle, c in self._champs.items()
        ]
        for cle, rendu in zip(self._champs, script.executer(taches), strict=True):
            if rendu.panne:
                self._pannes[cle] = rendu.panne
            for (page, _), sortie in zip(self._lues, rendu.sorties, strict=False):
                demande = script.preparation(sortie)
                if demande is None:
                    self._pannes[cle] = "ne renvoie pas un résultat valable dans « preparer »"
                else:
                    self._prets[cle, page.numero] = demande

    def noter(self, etapes: Mapping[str, list[list[Candidat]]]) -> None:
        """Écarte ou baisse des réponses, sur place."""
        pages = {page.numero: page for page, _ in self._lues}
        voulues = {cle: e for cle, e in etapes.items() if cle in self._champs}
        for cle, etape in voulues.items():
            for rang, candidats in enumerate(etape):
                etape[rang] = [c for c in candidats if self._permise(cle, c)]
        a_noter = {
            cle: [c for candidats in e for c in candidats]
            for cle, e in voulues.items()
            if cle not in self._pannes
        }
        a_noter = {cle: candidats for cle, candidats in a_noter.items() if candidats}
        taches = [
            script.Tache(
                "noter",
                self._champs[cle].script,
                [
                    {
                        "reponse": self._decrire(c),
                        "reperes": self._reperes[cle, c.page],
                        "page": self._page(pages[c.page]),
                    }
                    for c in candidats
                ],
            )
            for cle, candidats in a_noter.items()
        ]
        rendus = dict(zip(a_noter, script.executer(taches), strict=True))
        for cle, etape in voulues.items():
            rendu = rendus.get(cle, script.Rendu(panne=self._pannes.get(cle)))
            sorties = iter(rendu.sorties)
            for rang, candidats in enumerate(etape):
                notes = [_juger(c, next(sorties, None), rendu.panne) for c in candidats]
                etape[rang] = [c for c in notes if c is not None]

    def _permise(self, cle: str, c: Candidat) -> bool:
        demande = self._prets.get((cle, c.page))
        if demande is None or not c.mots:
            return True
        return script.permise(demande, self._reperes[cle, c.page], reperes.boite(c.mots))

    def _decrire(self, c: Candidat) -> dict[str, Any]:
        return {
            "texte": c.texte,
            "valeur": c.valeur,
            "ligne": self._lignes.get(c.mots[0].id, c.texte) if c.mots else c.texte,
            "page": c.page,
            "position": reperes.boite(c.mots) if c.mots else None,
            "score": c.score,
            "recherche": c.recherche,
        }


def _juger(c: Candidat, sortie: Any, panne: str | None) -> Candidat | None:
    lue = script.note(sortie)
    if panne or lue is None:
        # Sans avis du script, la réponse reste, mais une personne la vérifie.
        message = panne or "ne renvoie pas un résultat valable dans « noter »"
        raison = c.raison or f"Le script de recherche {message}"
        return replace(c, score=min(c.score, DOUTE), raison=raison)
    score, avis = lue
    if score == 0:
        return None
    if score >= c.score:
        return replace(c, raison=c.raison or avis)
    return replace(c, score=score, raison=c.raison or avis)


def rejuger(pages: Sequence[Page], attendu: TypeAttendu, champs: Sequence[Champ]) -> list[Champ]:
    """Une valeur trouvée par une autre méthode passe aussi devant le script de son champ."""
    avec = {c.cle for c in attendu.champs if c.script and not c.manuscrit}
    mots = {m.id: (page.numero, m) for page in pages for m in page.mots}
    etapes = {}
    for lu in champs:
        porteurs = [mots[id_] for id_ in lu.mots if id_ in mots]
        if lu.cle in avec and lu.valeur and lu.modele != "regles" and porteurs:
            seul = Candidat(
                lu.texte_lu or "",
                lu.valeur,
                [m for _, m in porteurs],
                lu.score or 0,
                0,
                lu.raison,
                page=porteurs[0][0],
            )
            etapes[lu.cle] = [[seul]]
    if not etapes:
        return list(champs)
    juges = [c for c in attendu.champs if c.cle in etapes]
    Juge([(page, lignes(page)) for page in pages], juges).noter(etapes)
    rendus = []
    for lu in champs:
        if lu.cle in etapes:
            reste = etapes[lu.cle][0]
            change: dict[str, Any] = (
                {"score": round(reste[0].score, 4), "raison": reste[0].raison}
                if reste
                else {
                    "valeur": None,
                    "texte_lu": None,
                    "mots": [],
                    "score": 0,
                    "raison": script.ECARTEE,
                }
            )
            lu = lu.model_copy(update=change)
        rendus.append(lu)
    return rendus
