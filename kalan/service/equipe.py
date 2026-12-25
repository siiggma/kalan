"""Donne les documents aux lecteurs, et les relance quand ils s'arrêtent."""

import logging
import multiprocessing
import shutil
import threading
import time
from collections import defaultdict
from contextlib import suppress
from dataclasses import dataclass, replace
from pathlib import Path

import psutil

from kalan.contrat import Code, Demande, Resultat
from kalan.service.coffre import Coffre, Illisible
from kalan.service.ouvrier import (
    Fabrique,
    Imprime,
    Lent,
    Outils,
    Travail,
    Tuyau,
    recevoir,
    travailler,
)
from kalan.service.suivi import Fiche, File, Suivi

FICHIER, RESULTAT = "fichier", "resultat"
_technique = logging.getLogger(__name__)
_GRACE = 5.0
"""Secondes laissées à un lecteur pour s'arrêter entre deux pages."""
_REPRISE = (1.0, 5.0, 30.0, 60.0)


@dataclass(frozen=True)
class Reglages:
    outils: Outils
    lecteurs: int = 1
    duree_max: float = 900
    """Secondes pour un document. Au-delà, le lecteur est arrêté."""
    imprime: Fabrique = Imprime
    lent: Fabrique = Lent


class Equipe:
    def __init__(self, dossier: Path, suivi: Suivi, coffre: Coffre, reglages: Reglages) -> None:
        self.dossier = dossier / "travail"
        self.suivi, self.coffre, self.reglages = suivi, coffre, reglages
        self.arret = threading.Event()
        self._reveil = threading.Condition()
        self._sommes: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        self._lecteurs = [
            _Lecteur(self, "rapide", rang, reglages.imprime) for rang in range(reglages.lecteurs)
        ]
        if reglages.outils.manuscrit or reglages.outils.second:
            self._lecteurs.append(_Lecteur(self, "lente", 0, reglages.lent))

    def demarrer(self) -> None:
        # Un arrêt brutal a pu laisser un fichier en clair.
        shutil.rmtree(self.dossier, ignore_errors=True)
        self.dossier.mkdir(parents=True, mode=0o700, exist_ok=True)
        self.suivi.reprendre()
        self.coffre.garder_seulement(self.suivi.vivants())
        for lecteur in self._lecteurs:
            lecteur.start()
        threading.Thread(target=self._nettoyer, name="nettoyage", daemon=True).start()

    def arreter(self) -> None:
        self.arret.set()
        self.reveiller()
        for lecteur in self._lecteurs:
            lecteur.join()
        shutil.rmtree(self.dossier, ignore_errors=True)

    def reveiller(self) -> None:
        with self._reveil:
            self._reveil.notify_all()

    def attendre(self, secondes: float) -> None:
        with self._reveil:
            if not self.arret.is_set():
                self._reveil.wait(secondes)

    def prets(self) -> int:
        return sum(x.pret for x in self._lecteurs)

    def pids(self) -> list[int]:
        return [pid for x in self._lecteurs if (pid := x.pid)]

    def noter(self, durees: dict[str, int]) -> None:
        with self._reveil:
            for etape, ms in durees.items():
                self._sommes[etape][0] += ms
                self._sommes[etape][1] += 1

    def durees(self) -> dict[str, int]:
        with self._reveil:
            return {etape: round(ms / n) for etape, (ms, n) in self._sommes.items()}

    def memoire(self) -> int:
        """En octets, avec les processus lancés par les lecteurs."""
        total = 0
        moi = psutil.Process()
        for processus in [moi, *moi.children(recursive=True)]:
            with suppress(psutil.Error):
                total += processus.memory_info().rss
        return total

    def _nettoyer(self) -> None:
        while not self.arret.wait(30):
            try:
                for id_ in self.suivi.faire_expirer():
                    self.coffre.effacer(id_)
            except Exception as erreur:
                _technique.error("Nettoyage impossible (%s)", type(erreur).__name__)


class _Lecteur(threading.Thread):
    """Un fil du service suit un processus, et un seul document à la fois."""

    def __init__(self, equipe: Equipe, file: File, rang: int, fabrique: Fabrique) -> None:
        super().__init__(name=f"{file}-{rang}", daemon=True)
        self._equipe, self._file, self._fabrique = equipe, file, fabrique
        self._contexte = multiprocessing.get_context("spawn")
        self._annuler = self._contexte.Event()
        self._processus: multiprocessing.process.BaseProcess | None = None
        self._tuyau: Tuyau | None = None
        self._pannes = 0
        self.pret = False

    @property
    def pid(self) -> int | None:
        return self._processus.pid if self._processus else None

    def run(self) -> None:
        equipe = self._equipe
        while not equipe.arret.is_set():
            try:
                if not self._preparer():
                    continue
                fiche = equipe.suivi.prendre(self._file)
                if fiche is None:
                    equipe.attendre(1)
                    continue
                self._traiter(fiche)
            except Exception as erreur:
                _technique.error("%s : %s", self.name, type(erreur).__name__)
                self._tuer()
                equipe.arret.wait(1)
        self._tuer()

    def _preparer(self) -> bool:
        if self._processus and self._processus.is_alive():
            return True
        self._tuer()
        self._annuler.clear()
        ici, la_bas = self._contexte.Pipe()
        outils = self._equipe.reglages.outils
        self._processus = self._contexte.Process(
            target=travailler,
            args=(la_bas, self._annuler, self._fabrique, outils),
            name=self.name,
            daemon=True,
        )
        self._processus.start()
        la_bas.close()
        self._tuyau = ici
        with suppress(EOFError, OSError):
            while not self._equipe.arret.is_set():
                if not ici.poll(0.5):
                    continue
                message, _ = recevoir(ici)
                if message["quoi"] == "pret":
                    self.pret, self._pannes = True, 0
                    _technique.info("%s : lecteur prêt", self.name)
                    return True
                _technique.error("%s ne démarre pas (%s)", self.name, message.get("genre"))
                break
        self._tuer()
        attente = _REPRISE[min(self._pannes, len(_REPRISE) - 1)]
        self._pannes += 1
        self._equipe.arret.wait(attente)
        return False

    def _tuer(self) -> None:
        self.pret = False
        if self._processus and self._processus.pid:
            with suppress(psutil.Error):
                # LibreOffice et llama.cpp ne s'arrêtent pas avec le lecteur.
                for enfant in psutil.Process(self._processus.pid).children(recursive=True):
                    with suppress(psutil.Error):
                        enfant.kill()
            self._processus.kill()
            self._processus.join()
        if self._tuyau:
            self._tuyau.close()
        self._processus = self._tuyau = None

    def _traiter(self, fiche: Fiche) -> None:
        equipe, debut = self._equipe, time.monotonic()
        dossier = equipe.dossier / fiche.id
        try:
            travail = self._ouvrir(fiche, dossier)
        except Illisible:
            equipe.suivi.echouer(fiche.id, Code.ERREUR_INTERNE, "Le fichier gardé est abîmé")
        else:
            self._suivre(fiche, travail, debut)
        finally:
            _effacer(dossier)
            if not equipe.suivi.a_garder(fiche.id):
                # Annulé, effacé ou en échec : le lecteur a pu écrire juste après l'effacement.
                equipe.coffre.effacer(fiche.id)
        _technique.info(
            "%s : essai %d, %.1f s, correlation %s",
            fiche.id,
            fiche.essai,
            time.monotonic() - debut,
            fiche.correlation,
        )

    def _ouvrir(self, fiche: Fiche, dossier: Path) -> Travail:
        equipe = self._equipe
        demande = Demande.model_validate_json(
            equipe.coffre.desceller(fiche.demande, f"demande/{fiche.id}")
        )
        _effacer(dossier)
        dossier.mkdir(mode=0o700)
        corrections = []
        if demande.options.memoire and fiche.file == "rapide":
            corrections = [
                equipe.coffre.desceller(contenu, f"correction/{fiche.application}/{id_}")
                for id_, contenu in equipe.suivi.corrections(
                    fiche.application, [t.code for t in demande.types]
                )
            ]
        types = f"[{','.join(t.model_dump_json() for t in demande.types)}]".encode()
        travail = Travail(
            dossier, "original", types, demande.options.model_dump_json().encode(), corrections
        )
        if fiche.file == "rapide":
            # Le nom d'origine n'est pas repris : il vient de l'extérieur.
            with (dossier / travail.fichier).open("wb") as sortie:
                for bloc in equipe.coffre.blocs(fiche.id, FICHIER):
                    sortie.write(bloc)
            return travail
        for numero in range(1, (fiche.pages or 0) + 1):
            if equipe.coffre.existe(fiche.id, f"page-{numero}"):
                image = equipe.coffre.lire(fiche.id, f"page-{numero}")
                (dossier / f"page-{numero}.jpg").write_bytes(image)
        return replace(travail, precedent=equipe.coffre.lire(fiche.id, RESULTAT))

    def _suivre(self, fiche: Fiche, travail: Travail, debut: float) -> None:
        equipe, suivi, tuyau = self._equipe, self._equipe.suivi, self._tuyau
        assert tuyau is not None
        self._annuler.clear()
        limite = debut + equipe.reglages.duree_max
        grace: float | None = None
        try:
            tuyau.send(travail)
            while True:
                if equipe.arret.is_set():
                    suivi.rendre(fiche.id)
                    self._tuer()
                    return
                if time.monotonic() > limite:
                    self._tuer()
                    suivi.echouer(fiche.id, Code.DUREE_DEPASSEE, "La lecture était trop longue")
                    return
                if grace is None and not suivi.en_cours(fiche.id):
                    self._annuler.set()
                    grace = time.monotonic() + _GRACE
                if grace is not None and time.monotonic() > grace:
                    self._tuer()
                    return
                if not tuyau.poll(0.25):
                    continue
                message, corps = recevoir(tuyau)
                if self._ranger(fiche, message, corps):
                    return
        except (EOFError, OSError, ValueError, KeyError):
            # Le processus est mort, ou a répondu n'importe quoi : il est remplacé.
            self._tuer()
            _technique.error("%s : le lecteur s'est arrêté", fiche.id)
            suivi.reessayer(fiche.id, Code.ARRETS_REPETES, "La lecture s'est arrêtée trois fois")

    def _ranger(self, fiche: Fiche, message: dict[str, object], corps: bytes) -> bool:
        """Vrai quand le lecteur a fini ce document."""
        suivi, coffre = self._equipe.suivi, self._equipe.coffre
        quoi = message["quoi"]
        if quoi == "etape":
            pages = message.get("pages")
            suivi.avancer(
                fiche.id, str(message["etape"]), pages if isinstance(pages, int) else None
            )
        elif quoi == "image":
            if suivi.en_cours(fiche.id):
                coffre.ecrire(fiche.id, f"page-{int(str(message['numero']))}", corps)
        elif quoi == "echec":
            genre = message.get("genre")
            _technique.warning("%s : %s %s", fiche.id, message["code"], genre or "")
            finir = suivi.reessayer if message["encore"] else suivi.echouer
            finir(fiche.id, str(message["code"]), str(message["titre"]))
        elif quoi == "fini":
            self._finir(fiche, message, corps)
        return quoi in ("fini", "echec", "annule")

    def _finir(self, fiche: Fiche, message: dict[str, object], corps: bytes) -> None:
        suivi, coffre = self._equipe.suivi, self._equipe.coffre
        resultat = Resultat.model_validate_json(corps)
        resultat.id = fiche.id
        coffre.ecrire(fiche.id, RESULTAT, resultat.model_dump_json().encode())
        pages = len(resultat.document.pages)
        if message["suite"]:
            suivi.continuer(fiche.id, pages)
        else:
            suivi.terminer(fiche.id, pages)
            self._equipe.noter(resultat.durees_ms)
        # L'application a gardé l'original : cette copie ne sert plus.
        coffre.retirer(fiche.id, FICHIER)
        self._equipe.reveiller()


def _effacer(dossier: Path, essais: int = 20) -> None:
    """Sous Windows, un fichier reste pris un instant après la mort d'un processus."""
    for _ in range(essais):
        shutil.rmtree(dossier, ignore_errors=True)
        if not dossier.exists():
            return
        time.sleep(0.1)
    _technique.error("%s : un dossier de travail n'a pas pu être effacé", dossier.name)
