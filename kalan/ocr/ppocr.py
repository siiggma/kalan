"""PP-OCRv6 pour le texte imprimé, avec les modèles livrés dans le paquet rapidocr."""

import sys
import threading
from dataclasses import replace
from typing import Any

import cv2
import numpy as np

from kalan.erreurs import CodeErreur, ErreurKalan
from kalan.ocr import Image, MotLu, Quadrilateres, recouvre
from kalan.profils import Profil

_ZONES_POUR_LE_SENS = 24
_ENCRE = 140
_HAUTEUR_LIGNE = (10, 150)
_OUBLIS_MAX = 30
_COUCHEE = 2.0
"""Hauteur sur largeur, à partir de laquelle une ligne est couchée."""
_COUCHEES_MAX = 20


class PpOcr:
    nom = "pp-ocrv6-small"

    def __init__(self, profil: Profil) -> None:
        # OpenVINO envoie des statistiques sur Internet dès son import. Kalan ne doit
        # contacter personne : le module d'envoi est rendu introuvable, et OpenVINO s'en passe.
        sys.modules["openvino_telemetry"] = None  # type: ignore[assignment]
        self._verrou = threading.Lock()
        try:
            from rapidocr import EngineType, RapidOCR

            moteur = EngineType(profil.moteur)
            fils = profil.fils_par_page
            reglages: dict[str, Any] = {
                "Global.log_level": "critical",
                # Aucune ligne n'est jetée en silence : un score bas reste visible.
                "Global.text_score": 0.0,
                "Global.return_word_box": True,
                "Global.max_side_len": 4000,
                "Det.engine_type": moteur,
                "Cls.engine_type": moteur,
                "Rec.engine_type": moteur,
                "EngineConfig.openvino.inference_num_threads": fils,
                # Sinon, deux moteurs en parallèle se fixent sur les mêmes cœurs.
                "EngineConfig.openvino.enable_cpu_pinning": False,
                "EngineConfig.onnxruntime.intra_op_num_threads": fils,
                "EngineConfig.onnxruntime.use_cuda": profil.gpu,
            }
            self._ocr = RapidOCR(params=reglages)
        except Exception as erreur:
            raise ErreurKalan(
                CodeErreur.MODELE_INDISPONIBLE, f"PP-OCRv6 ne se charge pas : {erreur}"
            ) from erreur

    def _appeler(self, image: Any, **options: bool) -> Any:
        # RapidOCR garde les options de l'appel dans l'objet : un seul appel à la fois.
        with self._verrou:
            try:
                return self._ocr(image, **options)
            except MemoryError as erreur:
                raise ErreurKalan(
                    CodeErreur.MODELE_INDISPONIBLE, "Mémoire insuffisante pour l'OCR"
                ) from erreur

    def zones(self, image: Image) -> Quadrilateres:
        zones = self._zones(image)
        if len(zones):
            return zones
        encre = np.argwhere(cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) < _ENCRE)
        if len(encre) == 0:
            return zones
        (h, g), (b, d) = encre.min(axis=0), encre.max(axis=0)
        marge = 30
        h, g = max(0, h - marge), max(0, g - marge)
        proches = self._zones(image[h : b + marge, g : d + marge])
        return np.asarray(proches + np.array([g, h]), dtype=np.float64)

    def _zones(self, image: Image) -> Quadrilateres:
        resultat = self._appeler(image, use_det=True, use_cls=False, use_rec=False)
        boites = getattr(resultat, "boxes", None)
        if boites is None or len(boites) == 0:
            return np.empty((0, 4, 2), dtype=np.float64)
        return np.asarray(boites, dtype=np.float64)

    def a_l_envers(self, image: Image, zones: Quadrilateres) -> bool:
        largeurs = zones[:, :, 0].max(axis=1) - zones[:, :, 0].min(axis=1)
        choisies = zones[np.argsort(-largeurs)[:_ZONES_POUR_LE_SENS]]
        bandes = []
        for zone in choisies:
            x0, y0 = np.maximum(zone.min(axis=0), 0).astype(int)
            x1, y1 = zone.max(axis=0).astype(int)
            if x1 > x0 and y1 > y0:
                bandes.append(image[y0:y1, x0:x1])
        votes = 0
        for bande in bandes:
            resultat = self._appeler(bande, use_det=False, use_cls=True, use_rec=False)
            sens, score = resultat.cls_res[0]
            votes += 1 if sens == "180" and score > 0.7 else -1
        return votes > 0

    def lire(self, image: Image) -> list[MotLu]:
        # Une ligne couchée est d'abord redressée : lue à l'envers, elle a des trous qui
        # passeraient pour du texte oublié.
        lignes = self._redresser(image, self._lignes(image), [])
        # Le modèle ne voit pas toujours un texte court isolé sur une grande page. Toute encre
        # restée sans mot est donc relue de près, pour ne rien perdre en silence.
        for g, h, d, b in _oublis(image, lignes):
            vues = [
                [MotLu(m.texte, _decaler(m.boite, g, h), m.score) for m in ligne]
                for ligne in self._lignes(image[h:b, g:d])
            ]
            # Un bandeau sombre passe pour de l'encre : ses mots clairs sont déjà lus.
            lignes += self._redresser(image, vues, lignes)
        couchees = [ligne for ligne in lignes if _est_couchee(ligne)]
        droites = [ligne for ligne in lignes if not _est_couchee(ligne)]
        return [mot for ligne in _ordonner(droites) + couchees for mot in ligne]

    def _redresser(
        self, image: Image, vues: list[list[MotLu]], lues: list[list[MotLu]]
    ) -> list[list[MotLu]]:
        """Les lignes nouvelles, les couchées relues dans le bon sens, sans mot en double."""
        deja = [mot.boite for ligne in lues for mot in ligne]
        relues = sum(_est_couchee(ligne) for ligne in lues)
        gardees = []
        # Un bout de ligne couchée est parfois vu à part : la plus longue passe en premier.
        for ligne in sorted(vues, key=_longueur, reverse=True):
            nouveaux = [mot for mot in ligne if not recouvre(mot.boite, deja)]
            if nouveaux and _est_couchee(nouveaux) and relues < _COUCHEES_MAX:
                relues += 1
                relue = self._relire_couchee(image, nouveaux)
                nouveaux = [mot for mot in relue if not recouvre(mot.boite, deja)]
                deja += [mot.boite for mot in nouveaux]
            if nouveaux:
                gardees.append(nouveaux)
        return gardees

    def _relire_couchee(self, image: Image, ligne: list[MotLu]) -> list[MotLu]:
        """RapidOCR couche ces lignes toujours du même côté : lues à l'envers, elles sont fausses.

        L'autre sens est essayé, et la lecture la plus sûre est gardée.
        """
        x0, y0, x1, y1 = _autour(ligne)
        marge = x1 - x0
        x0, y0 = max(0, x0 - marge // 2), max(0, y0 - marge)
        morceau = image[y0 : y1 + marge, x0 : x1 + marge // 2]
        tourne = np.ascontiguousarray(np.rot90(morceau, -1))
        lues = [li for li in self._lignes(tourne) if not _est_couchee(li)]
        descend = [replace(m, vertical="descend") for m in ligne]
        if not lues or _confiance(monte := max(lues, key=_longueur)) <= _confiance(ligne):
            return descend
        bas = y0 + morceau.shape[0]
        return [
            MotLu(m.texte, (x0 + h, bas - d, x0 + b, bas - g), m.score, "monte")
            for m in monte
            for g, h, d, b in [m.boite]
        ]

    def _lignes(self, image: Image) -> list[list[MotLu]]:
        # Un vote de toutes les lignes a déjà mis la page dans le bon sens. Seule, une ligne trompe
        # le modèle : « 551700 » écrit à la main devenait « 00L19S », lu à l'envers.
        resultat = self._appeler(image, use_det=True, use_cls=False, use_rec=True)
        if getattr(resultat, "txts", None) is None:
            return []
        lignes = []
        for ligne in resultat.word_results:
            mots = []
            for texte, score, points in ligne:
                if not texte.strip():
                    continue
                coins = np.asarray(points, dtype=np.float64)
                gauche, haut = coins.min(axis=0)
                droite, bas = coins.max(axis=0)
                boite = (float(gauche), float(haut), float(droite), float(bas))
                mots.append(MotLu(texte.strip(), boite, min(1.0, max(0.0, float(score)))))
            if mots:
                lignes.append(mots)
        return lignes


def _autour(ligne: list[MotLu]) -> tuple[int, int, int, int]:
    gauches, hauts, droites, bas = zip(*(m.boite for m in ligne), strict=True)
    return int(min(gauches)), int(min(hauts)), round(max(droites)), round(max(bas))


def _est_couchee(ligne: list[MotLu]) -> bool:
    x0, y0, x1, y1 = _autour(ligne)
    # « 1 » ou « l » est haut sans être couché.
    return y1 - y0 > _COUCHEE * (x1 - x0) and _longueur(ligne) > 1


def _longueur(ligne: list[MotLu]) -> int:
    return sum(len(m.texte) for m in ligne)


def _confiance(ligne: list[MotLu]) -> float:
    return sum(m.score * len(m.texte) for m in ligne) / _longueur(ligne)


def _oublis(image: Image, lignes: list[list[MotLu]]) -> list[tuple[int, int, int, int]]:
    """Zones avec de l'encre, de la taille d'une ligne, où aucun mot n'a été lu."""
    hauteur, largeur = image.shape[:2]
    encre = (cv2.cvtColor(image, cv2.COLOR_BGR2GRAY) < _ENCRE).astype(np.uint8)
    for ligne in lignes:
        couchee = _est_couchee(ligne)
        # Entre deux mots d'une ligne couchée, un bout de lettre n'est pas un texte oublié.
        for boite in [_autour(ligne)] if couchee else [mot.boite for mot in ligne]:
            g, h, d, b = (int(v) for v in boite)
            marge = max(4, (d - g if couchee else b - h) // 3)
            encre[max(0, h - marge) : b + marge, max(0, g - marge) : d + marge] = 0
    # Les lettres proches sont reliées pour former une ligne.
    reliee = cv2.morphologyEx(encre, cv2.MORPH_CLOSE, np.ones((5, 35), np.uint8))
    _, _, mesures, _ = cv2.connectedComponentsWithStats(reliee)
    candidats = [
        (int(x), int(y), int(large), int(haut))
        for x, y, large, haut, _ in mesures[1:]
        if _HAUTEUR_LIGNE[0] <= haut <= _HAUTEUR_LIGNE[1] and large >= max(10, 0.3 * haut)
    ]
    candidats.sort(key=lambda c: -c[2])
    return [
        (
            max(0, x - 2 * haut),
            max(0, y - haut),
            min(largeur, x + large + 2 * haut),
            min(hauteur, y + 2 * haut),
        )
        for x, y, large, haut in candidats[:_OUBLIS_MAX]
    ]


def _decaler(
    boite: tuple[float, float, float, float], x: int, y: int
) -> tuple[float, float, float, float]:
    return boite[0] + x, boite[1] + y, boite[2] + x, boite[3] + y


def _ordonner(lignes: list[list[MotLu]]) -> list[list[MotLu]]:
    """De haut en bas, puis de gauche à droite pour les lignes à la même hauteur."""
    restantes = sorted(lignes, key=lambda ligne: _milieu(ligne))
    rangees: list[list[list[MotLu]]] = []
    for ligne in restantes:
        if rangees:
            repere = rangees[-1][0][0].boite
            if _milieu(ligne) < repere[1] + 0.75 * (repere[3] - repere[1]):
                rangees[-1].append(ligne)
                continue
        rangees.append([ligne])
    return [ligne for r in rangees for ligne in sorted(r, key=lambda x: x[0].boite[0])]


def _milieu(ligne: list[MotLu]) -> float:
    return (ligne[0].boite[1] + ligne[0].boite[3]) / 2
