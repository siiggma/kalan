"""Suivi des traitements dans SQLite : clés, files, états, profils et corrections.

Le contenu d'un document n'est jamais lisible ici : demandes, profils et corrections sont scellés.
Le fichier doit rester sur un disque local.
"""

import hashlib
import secrets
import sqlite3
import threading
import time
from collections.abc import Callable, Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from kalan.contrat import Code, ErreurService, Etat

File = Literal["rapide", "lente"]
ESSAIS = 3
CORRECTIONS = 250
"""Par type : assez pour des dizaines de présentations."""
_FINIS = "('termine', 'echec', 'annule')"
_JOUR = 86_400

_TABLES = """
CREATE TABLE IF NOT EXISTS application (
    id INTEGER PRIMARY KEY, nom TEXT NOT NULL UNIQUE, empreinte BLOB NOT NULL UNIQUE,
    cree_le REAL NOT NULL);
CREATE TABLE IF NOT EXISTS traitement (
    id TEXT PRIMARY KEY, application INTEGER NOT NULL, cle TEXT NOT NULL,
    empreinte BLOB NOT NULL, demande BLOB, lot TEXT, priorite INTEGER NOT NULL,
    file TEXT NOT NULL DEFAULT 'rapide', etat TEXT NOT NULL, etape TEXT,
    pages_lues INTEGER NOT NULL DEFAULT 0, pages INTEGER, essai INTEGER NOT NULL DEFAULT 0,
    code TEXT, message TEXT, correlation TEXT, cree_le REAL NOT NULL, expire_le REAL,
    efface INTEGER NOT NULL DEFAULT 0, UNIQUE (application, cle));
CREATE INDEX IF NOT EXISTS traitement_file ON traitement (etat, file, priorite, cree_le);
CREATE TABLE IF NOT EXISTS profil (
    application INTEGER NOT NULL, code TEXT NOT NULL, contenu BLOB NOT NULL,
    PRIMARY KEY (application, code));
CREATE TABLE IF NOT EXISTS correction (
    application INTEGER NOT NULL, id TEXT NOT NULL, type TEXT NOT NULL, contenu BLOB NOT NULL,
    validee_le REAL NOT NULL, PRIMARY KEY (application, id));
CREATE INDEX IF NOT EXISTS correction_type ON correction (application, type, validee_le);
PRAGMA user_version = 1;
"""


@dataclass(frozen=True)
class Durees:
    """En secondes."""

    attente_fichier: float = 3600
    conservation: float = _JOUR
    trace: float = 7 * _JOUR
    """Un traitement effacé garde son numéro, sans contenu, pour répondre « effacé »."""


@dataclass(frozen=True)
class Fiche:
    id: str
    application: int
    demande: bytes
    lot: str | None
    file: File
    etat: Etat
    etape: str | None
    pages_lues: int
    pages: int | None
    essai: int
    code: str | None
    message: str | None
    correlation: str | None
    cree_le: float
    expire_le: float | None


@dataclass(frozen=True)
class Compte:
    en_attente: int
    en_cours: int
    termines: int
    echecs: int
    plus_ancien: float | None


class Suivi:
    def __init__(
        self, dossier: Path, durees: Durees | None = None, heure: Callable[[], float] = time.time
    ) -> None:
        self._durees, self._heure = durees or Durees(), heure
        self._verrou = threading.RLock()
        self._base = sqlite3.connect(
            dossier / "suivi.sqlite", timeout=30, check_same_thread=False, isolation_level=None
        )
        self._base.row_factory = sqlite3.Row
        # FULL : un traitement accepté survit à une coupure de courant. Une ligne effacée est
        # aussi recouverte dans le fichier.
        for reglage in ("journal_mode = WAL", "synchronous = FULL", "secure_delete = ON"):
            self._base.execute(f"PRAGMA {reglage}")
        self._base.executescript(_TABLES)

    def fermer(self) -> None:
        with self._verrou:
            self._base.close()

    # Applications

    def ajouter_application(self, nom: str) -> str:
        """Rend la clé. Elle n'est gardée nulle part : seule son empreinte l'est."""
        cle = f"kalan_{secrets.token_urlsafe(32)}"
        with self._ecrire() as base:
            try:
                base.execute(
                    "INSERT INTO application (nom, empreinte, cree_le) VALUES (?, ?, ?)",
                    (nom, _empreinte(cle), self._heure()),
                )
            except sqlite3.IntegrityError:
                raise ValueError(f"L'application « {nom} » a déjà une clé") from None
        return cle

    def retirer_application(self, nom: str) -> list[str] | None:
        """Rend les traitements à effacer du coffre, ou rien si le nom est inconnu."""
        with self._ecrire() as base:
            ligne = base.execute("SELECT id FROM application WHERE nom = ?", (nom,)).fetchone()
            if ligne is None:
                return None
            ids = base.execute("SELECT id FROM traitement WHERE application = ?", (ligne["id"],))
            effaces = [x["id"] for x in ids]
            for table in ("traitement", "profil", "correction"):
                base.execute(f"DELETE FROM {table} WHERE application = ?", (ligne["id"],))
            base.execute("DELETE FROM application WHERE id = ?", (ligne["id"],))
        return effaces

    def applications(self) -> list[str]:
        return [x["nom"] for x in self._lire("SELECT nom FROM application ORDER BY nom")]

    def reconnaitre(self, cle: str) -> int | None:
        lignes = self._lire("SELECT id FROM application WHERE empreinte = ?", _empreinte(cle))
        return int(lignes[0]["id"]) if lignes else None

    # Traitements

    def creer(
        self,
        application: int,
        cle: str,
        demande: bytes,
        sceller: Callable[[str], bytes],
        lot: str | None = None,
        priorite: int = 0,
        correlation: str | None = None,
        maximum: int = 1000,
    ) -> tuple[Fiche, bool]:
        """Rend le traitement, et vrai s'il vient d'être créé."""
        empreinte = hashlib.sha256(demande).digest()
        with self._ecrire() as base:
            deja = base.execute(
                "SELECT * FROM traitement WHERE application = ? AND cle = ?", (application, cle)
            ).fetchone()
            if deja and not deja["efface"]:
                if deja["empreinte"] != empreinte:
                    raise ErreurService(
                        Code.CLE_DEJA_UTILISEE, "Cette clé sert déjà à une autre demande"
                    )
                return _fiche(deja), False
            attente = base.execute(
                f"SELECT count(*) FROM traitement WHERE application = ? AND NOT efface"
                f" AND etat NOT IN {_FINIS}",
                (application,),
            ).fetchone()[0]
            if attente >= maximum:
                raise ErreurService(Code.FILE_PLEINE, "Trop de documents en attente")
            if deja:
                base.execute("DELETE FROM traitement WHERE id = ?", (deja["id"],))
            id_ = f"tr_{secrets.token_hex(12)}"
            maintenant = self._heure()
            base.execute(
                "INSERT INTO traitement (id, application, cle, empreinte, demande, lot, priorite,"
                " etat, correlation, cree_le, expire_le) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    id_,
                    application,
                    cle,
                    empreinte,
                    sceller(id_),
                    lot,
                    priorite,
                    Etat.ATTEND_FICHIER.value,
                    correlation,
                    maintenant,
                    maintenant + self._durees.attente_fichier,
                ),
            )
            return self._une(id_), True

    def trouver(self, application: int, id_: str) -> Fiche:
        lignes = self._lire(
            "SELECT * FROM traitement WHERE id = ? AND application = ?", id_, application
        )
        if not lignes:
            raise ErreurService(Code.INCONNU, "Traitement inconnu")
        if lignes[0]["efface"]:
            raise ErreurService(Code.EFFACE, "Ce traitement a été effacé")
        return _fiche(lignes[0])

    def du_lot(self, application: int, lot: str) -> list[Fiche]:
        lignes = self._lire(
            "SELECT * FROM traitement WHERE application = ? AND lot = ? AND NOT efface"
            " ORDER BY cree_le, id",
            application,
            lot,
        )
        return [_fiche(x) for x in lignes]

    def fichier_recu(self, id_: str) -> bool:
        """Faux si un autre envoi a fini avant, ou si le traitement est annulé entre-temps."""
        return self._changer(
            "UPDATE traitement SET etat = 'en_attente', expire_le = NULL"
            " WHERE id = ? AND etat = 'attend_fichier' AND NOT efface",
            id_,
        )

    def prendre(self, file: File) -> Fiche | None:
        with self._ecrire() as base:
            ligne = base.execute(
                "SELECT id FROM traitement WHERE etat = 'en_attente' AND file = ? AND NOT efface"
                " ORDER BY priorite DESC, cree_le, id LIMIT 1",
                (file,),
            ).fetchone()
            if ligne is None:
                return None
            base.execute(
                "UPDATE traitement SET etat = 'en_cours', essai = essai + 1, etape = NULL,"
                " pages_lues = CASE file WHEN 'rapide' THEN 0 ELSE pages_lues END WHERE id = ?",
                (ligne["id"],),
            )
            return self._une(ligne["id"])

    def avancer(self, id_: str, etape: str, pages_lues: int | None = None) -> bool:
        """Faux si le traitement a été annulé : le lecteur doit s'arrêter."""
        return self._changer(
            "UPDATE traitement SET etape = ?, pages_lues = coalesce(?, pages_lues)"
            " WHERE id = ? AND etat = 'en_cours'",
            etape,
            pages_lues,
            id_,
        )

    def en_cours(self, id_: str) -> bool:
        return bool(self._lire("SELECT 1 FROM traitement WHERE id = ? AND etat = 'en_cours'", id_))

    def continuer(self, id_: str, pages: int) -> bool:
        """L'imprimé est lu : la suite passe dans la file lente, avec ses propres essais."""
        return self._changer(
            "UPDATE traitement SET etat = 'en_attente', file = 'lente', etape = NULL, essai = 0,"
            " pages = ?, pages_lues = ? WHERE id = ? AND etat = 'en_cours'",
            pages,
            pages,
            id_,
        )

    def terminer(self, id_: str, pages: int) -> bool:
        return self._changer(
            "UPDATE traitement SET etat = 'termine', etape = NULL, pages = ?, pages_lues = ?,"
            " expire_le = ? WHERE id = ? AND etat = 'en_cours'",
            pages,
            pages,
            self._heure() + self._durees.conservation,
            id_,
        )

    def echouer(self, id_: str, code: str, message: str) -> bool:
        return self._changer(
            "UPDATE traitement SET etat = 'echec', etape = NULL, code = ?, message = ?,"
            " expire_le = ? WHERE id = ? AND etat = 'en_cours'",
            code,
            message,
            self._heure() + self._durees.conservation,
            id_,
        )

    def reessayer(self, id_: str, code: str, message: str) -> bool:
        """Remet en attente, ou finit en échec après le dernier essai."""
        with self._ecrire():
            if self._changer(
                "UPDATE traitement SET etat = 'en_attente', etape = NULL"
                " WHERE id = ? AND etat = 'en_cours' AND essai < ?",
                id_,
                ESSAIS,
            ):
                return True
            return self.echouer(id_, code, message)

    def rendre(self, id_: str) -> bool:
        """Le service s'arrête proprement : cet essai ne compte pas."""
        return self._changer(
            "UPDATE traitement SET etat = 'en_attente', etape = NULL, essai = essai - 1"
            " WHERE id = ? AND etat = 'en_cours'",
            id_,
        )

    def annuler(self, id_: str) -> bool:
        return self._changer(
            "UPDATE traitement SET etat = 'annule', etape = NULL, expire_le = ?"
            f" WHERE id = ? AND etat NOT IN {_FINIS}",
            self._heure() + self._durees.conservation,
            id_,
        )

    def effacer(self, id_: str) -> None:
        """Ne garde que le numéro. Un document en cours est annulé en même temps."""
        self._changer(
            "UPDATE traitement SET efface = 1, demande = NULL, empreinte = x'', message = NULL,"
            " etat = CASE WHEN etat IN ('termine', 'echec') THEN etat ELSE 'annule' END,"
            " expire_le = ? WHERE id = ?",
            self._heure() + self._durees.trace,
            id_,
        )

    def reprendre(self) -> None:
        """Au démarrage : ce qui était en cours a été coupé par un arrêt."""
        for ligne in self._lire("SELECT id FROM traitement WHERE etat = 'en_cours'"):
            self.reessayer(ligne["id"], Code.ARRETS_REPETES, "La lecture s'est arrêtée trois fois")

    def faire_expirer(self) -> list[str]:
        """Efface ce qui a dépassé sa durée, et rend les numéros à retirer du coffre."""
        maintenant = self._heure()
        with self._ecrire() as base:
            base.execute("DELETE FROM traitement WHERE efface AND expire_le < ?", (maintenant,))
            passes = base.execute(
                "SELECT id FROM traitement WHERE NOT efface AND expire_le < ?", (maintenant,)
            ).fetchall()
            for ligne in passes:
                self.effacer(ligne["id"])
        return [x["id"] for x in passes]

    def vivants(self) -> list[str]:
        return [x["id"] for x in self._lire("SELECT id FROM traitement WHERE NOT efface")]

    def a_garder(self, id_: str) -> bool:
        """Faux quand plus personne n'a besoin des fichiers de ce traitement."""
        requete = "SELECT 1 FROM traitement WHERE id = ? AND NOT efface"
        return bool(self._lire(f"{requete} AND etat NOT IN ('echec', 'annule')", id_))

    def compter(self) -> Compte:
        nombres = {
            x["etat"]: x["n"]
            for x in self._lire("SELECT etat, count(*) AS n FROM traitement GROUP BY etat")
        }
        ancien = self._lire("SELECT min(cree_le) AS m FROM traitement WHERE etat = 'en_attente'")
        depuis = ancien[0]["m"]
        return Compte(
            nombres.get("en_attente", 0),
            nombres.get("en_cours", 0),
            nombres.get("termine", 0),
            nombres.get("echec", 0),
            None if depuis is None else max(0.0, self._heure() - depuis),
        )

    # Profils et corrections

    def ranger_profil(self, application: int, code: str, contenu: bytes) -> None:
        self._changer(
            "INSERT INTO profil VALUES (?, ?, ?)"
            " ON CONFLICT (application, code) DO UPDATE SET contenu = excluded.contenu",
            application,
            code,
            contenu,
        )

    def profil(self, application: int, code: str) -> bytes | None:
        lignes = self._lire(
            "SELECT contenu FROM profil WHERE application = ? AND code = ?", application, code
        )
        return bytes(lignes[0]["contenu"]) if lignes else None

    def retirer_profil(self, application: int, code: str) -> bool:
        return self._changer(
            "DELETE FROM profil WHERE application = ? AND code = ?", application, code
        )

    def ranger_correction(
        self, application: int, id_: str, type_: str, validee_le: float, contenu: bytes
    ) -> None:
        with self._ecrire() as base:
            base.execute(
                "INSERT OR REPLACE INTO correction (application, id, type, contenu, validee_le)"
                " VALUES (?, ?, ?, ?, ?)",
                (application, id_, type_, contenu, validee_le),
            )
            base.execute(
                "DELETE FROM correction WHERE application = ? AND type = ? AND id NOT IN ("
                " SELECT id FROM correction WHERE application = ? AND type = ?"
                " ORDER BY validee_le DESC, id LIMIT ?)",
                (application, type_, application, type_, CORRECTIONS),
            )

    def retirer_correction(self, application: int, id_: str) -> bool:
        return self._changer(
            "DELETE FROM correction WHERE application = ? AND id = ?", application, id_
        )

    def corrections(self, application: int, types: Sequence[str]) -> list[tuple[str, bytes]]:
        """De la plus récente à la plus ancienne."""
        marques = ", ".join("?" * len(types))
        lignes = self._lire(
            f"SELECT id, contenu FROM correction WHERE application = ? AND type IN ({marques})"
            " ORDER BY validee_le DESC, id",
            application,
            *types,
        )
        return [(x["id"], bytes(x["contenu"])) for x in lignes]

    # Base

    def _une(self, id_: str) -> Fiche:
        return _fiche(self._lire("SELECT * FROM traitement WHERE id = ?", id_)[0])

    def _lire(self, requete: str, *valeurs: object) -> list[sqlite3.Row]:
        with self._verrou:
            return self._base.execute(requete, valeurs).fetchall()

    def _changer(self, requete: str, *valeurs: object) -> bool:
        with self._verrou:
            return self._base.execute(requete, valeurs).rowcount > 0

    @contextmanager
    def _ecrire(self) -> Iterator[sqlite3.Connection]:
        """Tout ou rien. Une écriture dans une autre rejoint la première."""
        with self._verrou:
            if self._base.in_transaction:
                yield self._base
                return
            self._base.execute("BEGIN IMMEDIATE")
            try:
                yield self._base
            except BaseException:
                self._base.execute("ROLLBACK")
                raise
            self._base.execute("COMMIT")


def _empreinte(cle: str) -> bytes:
    # La clé est tirée au hasard sur 256 bits : une empreinte lente n'apporterait rien.
    return hashlib.sha256(cle.encode()).digest()


def _fiche(ligne: sqlite3.Row) -> Fiche:
    return Fiche(
        id=ligne["id"],
        application=ligne["application"],
        demande=bytes(ligne["demande"] or b""),
        lot=ligne["lot"],
        file=ligne["file"],
        etat=Etat(ligne["etat"]),
        etape=ligne["etape"],
        pages_lues=ligne["pages_lues"],
        pages=ligne["pages"],
        essai=ligne["essai"],
        code=ligne["code"],
        message=ligne["message"],
        correlation=ligne["correlation"],
        cree_le=ligne["cree_le"],
        expire_le=ligne["expire_le"],
    )
