"""Tests d'acceptation de Kalan Engine : vrai serveur, vrai client et vrais processus."""

import json
import logging
import socket
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import corpus
import fabrique
import psutil
import pytest
import uvicorn
from faux_traiteur import FausseEcriture, Faux, Panne, SansReseau
from PIL import ImageDraw

from kalan import Kalan, chaine
from kalan.client import KalanEngine, ServiceInjoignable
from kalan.contrat import (
    Code,
    Correction,
    Demande,
    ErreurService,
    Etat,
    Options,
    Traitement,
)
from kalan.extraction.second import ABSENT
from kalan.service import demarrage
from kalan.service.api import Service, creer
from kalan.service.equipe import Reglages
from kalan.service.ouvrier import Fabrique, Imprime, Manuscrit, Outils, Second
from kalan.service.suivi import Durees, Suivi
from kalan.types import TypeAttendu

SCHEMA = Path(__file__).parents[1] / "docs" / "openapi.json"
SECRET = "Awa-Essai-100001"


class Essai:
    def __init__(self, dossier: Path, reglages: Reglages, durees: Durees, attente_max: int) -> None:
        self.dossier = dossier
        base = demarrage.preparer(dossier, "cpu_8go")
        self.service = Service(dossier, reglages, base.machine, durees, attente_max)
        self.app = creer(self.service)
        with socket.socket() as prise:
            prise.bind(("127.0.0.1", 0))
            self.adresse = f"http://127.0.0.1:{prise.getsockname()[1]}"
        port = int(self.adresse.rsplit(":", 1)[1])
        reglage = uvicorn.Config(self.app, port=port, log_config=None, access_log=False)
        self.serveur = uvicorn.Server(reglage)
        self._fil = threading.Thread(target=self.serveur.run, daemon=True)

    def demarrer(self) -> None:
        self._fil.start()
        attendre(lambda: self.serveur.started)

    def arreter(self) -> None:
        self.serveur.should_exit = True
        self._fil.join(30)

    def client(self, nom: str = "colibri") -> KalanEngine:
        cle = demarrage.creer_cle(self.dossier, nom, None, "")
        return KalanEngine(self.adresse, cle)

    @property
    def equipe(self) -> Any:
        return self.app.state.outils.equipe


@contextmanager
def lancer(
    dossier: Path,
    fabrique_: Fabrique = Faux,
    lecteurs: int = 1,
    duree_max: float = 60,
    durees: Durees | None = None,
    attente_max: int = 1000,
    manuscrit: bool = False,
    second: bool = False,
) -> Iterator[Essai]:
    profil = demarrage.preparer(dossier, "cpu_8go").reglages.outils.profil
    rien = Manuscrit(dossier, dossier, dossier) if manuscrit else None
    autre = Second(dossier, dossier) if second else None
    outils = Outils(profil, modeles=dossier / "modeles", manuscrit=rien, second=autre)
    reglages = Reglages(outils, lecteurs, duree_max, fabrique_, FausseEcriture)
    essai = Essai(dossier, reglages, durees or Durees(), attente_max)
    essai.demarrer()
    try:
        yield essai
    finally:
        essai.arreter()


def attendre(vrai: Callable[[], object], secondes: float = 30) -> None:
    fin = time.monotonic() + secondes
    while not vrai():
        assert time.monotonic() < fin, "trop long"
        time.sleep(0.02)


def deposer(kalan: KalanEngine, dossier: Path, ordre: str, cle: str = "a", **autres: Any) -> str:
    fichier = dossier / f"{cle}.txt"
    fichier.write_text(ordre, encoding="utf-8")
    traitement = kalan.declarer(Demande(cle=cle, nom=SECRET, **autres))
    kalan.envoyer(traitement.id, fichier)
    return traitement.id


def fichiers(dossier: Path) -> list[Path]:
    return [
        f for nom in ("traitements", "travail") for f in (dossier / nom).rglob("*") if f.is_file()
    ]


def refus(action: Callable[[], object]) -> str:
    with pytest.raises(ErreurService) as erreur:
        action()
    return erreur.value.code


@pytest.fixture(scope="module")
def commun(tmp_path_factory: pytest.TempPathFactory) -> Iterator[tuple[Essai, KalanEngine]]:
    with lancer(tmp_path_factory.mktemp("commun"), lecteurs=2) as essai:
        yield essai, essai.client()


Commun = tuple[Essai, KalanEngine]


def test_la_meme_demande_ne_cree_qu_un_traitement(commun: Commun, tmp_path: Path) -> None:
    _, kalan = commun
    un = deposer(kalan, tmp_path, "normal bonjour", "double")
    deux = deposer(kalan, tmp_path, "normal bonjour", "double")
    assert un == deux
    assert kalan.attendre(un).etat is Etat.TERMINE
    autre = Demande(cle="double", nom="autre")
    assert refus(lambda: kalan.declarer(autre)) == Code.CLE_DEJA_UTILISEE


def test_lire_en_une_fois_et_tout_effacer(commun: Commun, tmp_path: Path) -> None:
    essai, kalan = commun
    fichier = tmp_path / "a.txt"
    fichier.write_text(f"normal {SECRET}", encoding="utf-8")
    images: dict[int, bytes] = {}
    resultat = kalan.lire(fichier, cle="une-fois", image=images.__setitem__)
    assert resultat.document.pages[0].mots[0].texte == SECRET
    assert images == {1: b"image-secrete"}
    assert not (essai.dossier / "traitements" / resultat.id).exists()
    assert refus(lambda: kalan.resultat(resultat.id)) == Code.EFFACE
    # La même clé peut resservir : la nouvelle lecture ne dépend pas de l'ancienne.
    assert kalan.lire(fichier, cle="une-fois").id != resultat.id


def test_un_lecteur_tue_est_relance(commun: Commun, tmp_path: Path) -> None:
    _, kalan = commun
    id_ = deposer(kalan, tmp_path, "mourir_une_fois reprise", "tue")
    fini = kalan.attendre(id_)
    assert (fini.etat, fini.essai) == (Etat.TERMINE, 2)


def test_un_fichier_piege_n_arrete_que_son_lecteur(commun: Commun, tmp_path: Path) -> None:
    _, kalan = commun
    piege = deposer(kalan, tmp_path, "mourir", "piege")
    sain = deposer(kalan, tmp_path, "normal", "sain")
    assert kalan.attendre(sain).etat is Etat.TERMINE
    fini = kalan.attendre(piege)
    assert (fini.etat, fini.essai) == (Etat.ECHEC, 3)
    assert fini.erreur is not None and fini.erreur.code == Code.ARRETS_REPETES


def test_une_erreur_du_fichier_n_est_pas_reessayee(commun: Commun, tmp_path: Path) -> None:
    essai, kalan = commun
    fini = kalan.attendre(deposer(kalan, tmp_path, "refuser", "protege"))
    assert fini.essai == 1
    assert fini.erreur is not None
    assert (fini.erreur.code, fini.erreur.title) == (Code.FICHIER_PROTEGE, "PDF avec mot de passe")
    attendre(lambda: not (essai.dossier / "traitements" / fini.id).exists())


def test_une_application_ne_voit_pas_l_autre(commun: Commun, tmp_path: Path) -> None:
    essai, kalan = commun
    autre = essai.client("autre")
    id_ = deposer(kalan, tmp_path, "normal", "prive", lot="lot-prive")
    kalan.attendre(id_)
    for action in (autre.suivre, autre.annuler, autre.effacer, autre.resultat):
        assert refus(lambda faire=action: faire(id_)) == Code.INCONNU
    assert refus(lambda: autre.image(id_, 1)) == Code.INCONNU
    assert refus(lambda: autre.annuler_lot("lot-prive")) == Code.INCONNU
    kalan.ranger_profil("prive", corpus.TYPES)
    assert refus(lambda: autre.profil("prive")) == Code.INCONNU
    assert kalan.suivre(id_).etat is Etat.TERMINE


@pytest.mark.parametrize("cle", ["", "kalan_inventee"])
def test_cle_refusee(commun: Commun, cle: str) -> None:
    essai, _ = commun
    inconnu = KalanEngine(essai.adresse, cle)
    assert inconnu.sante()
    assert refus(inconnu.etat) == Code.CLE_REFUSEE
    assert refus(lambda: inconnu.declarer(Demande(cle="a"))) == Code.CLE_REFUSEE


@pytest.mark.parametrize("ordre", ["pages", "bloquer"])
def test_annuler_pendant_la_lecture(tmp_path: Path, ordre: str) -> None:
    with lancer(tmp_path / "s") as essai:
        kalan = essai.client()
        id_ = deposer(kalan, tmp_path, ordre)
        attendre(lambda: kalan.suivre(id_).pages_lues)
        assert kalan.annuler(id_).etat is Etat.ANNULE
        assert refus(lambda: kalan.resultat(id_)) == Code.INCONNU
        # Le lecteur redevient libre, sans rien laisser.
        assert kalan.attendre(deposer(kalan, tmp_path, "normal", "b")).etat is Etat.TERMINE
        assert not (essai.dossier / "traitements" / id_).exists()
        assert not any((essai.dossier / "travail").iterdir())


def test_annuler_un_lot(tmp_path: Path) -> None:
    with lancer(tmp_path / "s") as essai:
        kalan = essai.client()
        for cle in "abc":
            deposer(kalan, tmp_path, "pages", cle, lot="lot-1")
        assert [t.etat for t in kalan.annuler_lot("lot-1").traitements] == [Etat.ANNULE] * 3


def test_une_lecture_trop_longue_est_arretee(tmp_path: Path) -> None:
    with lancer(tmp_path / "s", duree_max=1) as essai:
        kalan = essai.client()
        fini = kalan.attendre(deposer(kalan, tmp_path, "bloquer"))
        assert fini.erreur is not None and fini.erreur.code == Code.DUREE_DEPASSEE
        assert kalan.attendre(deposer(kalan, tmp_path, "normal", "b")).etat is Etat.TERMINE


def test_un_arret_ne_perd_rien(tmp_path: Path) -> None:
    dossier = tmp_path / "s"
    with lancer(dossier) as essai:
        kalan = essai.client()
        cle = kalan._cle
        en_cours = deposer(kalan, tmp_path, "bloquer", "a")
        attendre(lambda: kalan.suivre(en_cours).etat is Etat.EN_COURS)
        suivant = deposer(kalan, tmp_path, "normal", "b")
    with lancer(dossier) as essai:
        kalan = KalanEngine(essai.adresse, cle)
        attendre(lambda: kalan.suivre(en_cours).etat is Etat.EN_COURS)
        assert kalan.suivre(en_cours).essai == 1, "un arrêt normal ne compte pas comme un essai"
        kalan.annuler(en_cours)
        assert kalan.attendre(suivant).etat is Etat.TERMINE


def test_reprise_apres_un_arret_brutal(tmp_path: Path) -> None:
    """La base garde un traitement « en cours » que plus personne ne lit."""
    suivi = Suivi(tmp_path)
    suivi.ajouter_application("a")
    fiche, _ = suivi.creer(1, "x", b"{}", lambda _: b"")
    assert suivi.prendre("rapide") is None, "le fichier n'est pas encore là"
    suivi.fichier_recu(fiche.id)
    for essai in (1, 2, 3):
        prise = suivi.prendre("rapide")
        assert prise is not None and prise.essai == essai
        suivi.fermer()
        suivi = Suivi(tmp_path)
        suivi.reprendre()
    assert suivi.trouver(1, fiche.id).code == Code.ARRETS_REPETES
    suivi.fermer()


def test_priorite_puis_ordre_d_arrivee(tmp_path: Path) -> None:
    suivi = Suivi(tmp_path)
    ids = {}
    for cle, priorite in (("a", 0), ("b", 0), ("c", 9)):
        ids[suivi.creer(1, cle, b"", lambda _: b"", priorite=priorite)[0].id] = cle
    for id_ in ids:
        suivi.fichier_recu(id_)
    pris = [suivi.prendre("rapide") for _ in ids]
    assert [ids[f.id] for f in pris if f] == ["c", "a", "b"]
    suivi.fermer()


def test_rien_ne_reste_en_clair_ni_dans_les_journaux(
    tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    with lancer(tmp_path / "s") as essai:
        kalan = essai.client()
        fini = kalan.attendre(deposer(kalan, tmp_path, f"normal {SECRET}"))
        kalan.attendre(deposer(kalan, tmp_path, f"planter {SECRET}", "b"))
        kalan.ranger_profil("profil", [corpus.FACTURE.model_copy(update={"nom": SECRET})])
        gardes = fichiers(essai.dossier)
        assert gardes, "le résultat attend l'application"
        for fichier in (f for f in essai.dossier.rglob("*") if f.is_file()):
            if fichier.name != "service.verrou":
                assert SECRET.encode() not in fichier.read_bytes(), fichier
        kalan.effacer(fini.id)
        assert not [f for f in fichiers(essai.dossier) if fini.id in str(f)]
    assert SECRET not in caplog.text


def test_un_traitement_oublie_est_efface(tmp_path: Path) -> None:
    durees = Durees(attente_fichier=0, conservation=0, trace=3600)
    with lancer(tmp_path / "s", durees=durees) as essai:
        kalan = essai.client()
        jamais_envoye = kalan.declarer(Demande(cle="jamais")).id
        outils = essai.app.state.outils
        time.sleep(0.01)
        assert jamais_envoye in outils.suivi.faire_expirer()
        assert refus(lambda: kalan.suivre(jamais_envoye)) == Code.EFFACE


def test_file_pleine(tmp_path: Path) -> None:
    with lancer(tmp_path / "s", attente_max=1) as essai:
        kalan = essai.client()
        kalan.declarer(Demande(cle="a"))
        demande = Demande(cle="b").model_dump_json().encode()
        with pytest.raises(ErreurService) as erreur:
            kalan._demander(
                "POST", "/v1/traitements", Demande.model_validate_json(demande), None, 1
            )
        assert (erreur.value.code, erreur.value.reessayable) == (Code.FILE_PLEINE, True)


def test_un_lecteur_qui_ne_demarre_pas_laisse_le_service_debout(tmp_path: Path) -> None:
    with lancer(tmp_path / "s", Panne) as essai:
        kalan = essai.client()
        id_ = deposer(kalan, tmp_path, "normal")
        time.sleep(1)
        assert kalan.suivre(id_).etat is Etat.EN_ATTENTE
        assert kalan.etat().lecteurs_actifs == 0


def test_envoi_abime_ou_trop_grand(commun: Commun, tmp_path: Path) -> None:
    essai, kalan = commun
    fichier = tmp_path / "f.txt"
    fichier.write_text("normal", encoding="utf-8")
    id_ = kalan.declarer(Demande(cle="abime", taille=999)).id

    def envoyer(entetes: dict[str, str]) -> object:
        return kalan._demander("PUT", f"/v1/traitements/{id_}/fichier", fichier, entetes, 1)

    longueur = {"Content-Length": "6"}
    assert refus(lambda: envoyer(longueur)) == Code.FICHIER_INCOMPLET
    faux = longueur | {"Content-Digest": f"sha-256=:{'A' * 43}=:"}
    assert refus(lambda: envoyer(faux)) == Code.FICHIER_INCOMPLET
    assert refus(lambda: envoyer(longueur | {"Content-Digest": "md5=:x:"})) == Code.DEMANDE_INVALIDE
    assert kalan.suivre(id_).etat is Etat.ATTEND_FICHIER, "un nouvel envoi reste possible"
    assert not fichiers(essai.dossier / "traitements" / id_)
    geant = Demande(cle="geant", taille=10**12)
    assert refus(lambda: kalan.declarer(geant)) == Code.FICHIER_TROP_GRAND


@pytest.mark.parametrize(
    ("demande", "code"),
    [
        (Demande(cle="x1", options=Options(second_lecteur="toujours")), Code.DEMANDE_INVALIDE),
        (Demande(cle="x2", options=Options(modele="0" * 64)), Code.MODELE_INCONNU),
        (Demande(cle="x3", profil="absent"), Code.INCONNU),
    ],
)
def test_demande_que_ce_serveur_ne_peut_pas_suivre(
    commun: Commun, demande: Demande, code: Code
) -> None:
    assert refus(lambda: commun[1].declarer(demande)) == code


def test_une_demande_mal_ecrite_ne_revient_pas_dans_l_erreur(commun: Commun) -> None:
    essai, kalan = commun
    connexion = kalan._ouvrir()
    entetes = {"Authorization": f"Bearer {kalan._cle}", "X-Correlation-Id": "c-7"}
    entetes["Content-Type"] = "application/json"
    corps = json.dumps({"cle": "a", "types": [{"code": SECRET}]})
    connexion.request("POST", "/v1/traitements", corps, entetes)
    reponse = connexion.getresponse()
    lu = reponse.read().decode()
    connexion.close()
    assert reponse.status == 422
    assert reponse.headers["Content-Type"] == "application/problem+json"
    assert json.loads(lu)["correlation"] == "c-7"
    assert SECRET not in lu
    assert "types.0.code" in lu
    assert essai.serveur.started


def test_pages_d_un_gros_resultat(commun: Commun, tmp_path: Path) -> None:
    _, kalan = commun
    id_ = deposer(kalan, tmp_path, "normal", "pages")
    kalan.attendre(id_)
    assert [p.numero for p in kalan.resultat(id_, "2-9").document.pages] == [2, 3]
    assert refus(lambda: kalan.resultat(id_, "tout")) == Code.DEMANDE_INVALIDE


def test_etat_et_capacites(commun: Commun) -> None:
    _, kalan = commun
    attendre(lambda: kalan.etat().lecteurs_actifs == 2)
    assert kalan.etat().memoire_mo > 0
    lues = kalan.capacites()
    assert "pdf" in lues.formats and "openvino" in lues.moteurs
    assert not (lues.second_lecteur or lues.manuscrit or lues.scores_calibres)
    assert kalan.modeles() == []


def test_service_arrete(tmp_path: Path) -> None:
    with lancer(tmp_path / "s") as essai:
        kalan = essai.client()
    assert not kalan.sante()
    with pytest.raises(ServiceInjoignable):
        kalan._demander("GET", "/v1/etat", essais=1)


def test_aucun_processus_ne_reste(tmp_path: Path) -> None:
    with lancer(tmp_path / "s", lecteurs=2) as essai:
        attendre(lambda: essai.equipe.prets() == 2)
        pids = essai.equipe.pids()
    assert not [p for p in pids if psutil.pid_exists(p)]


def test_connexion_locale(tmp_path: Path) -> None:
    fichier = tmp_path / "connexion.json"
    with lancer(tmp_path / "s") as essai:
        demarrage.creer_cle(essai.dossier, "colibri", fichier, essai.adresse)
        with KalanEngine.local(fichier) as kalan:
            assert kalan.etat().echecs == 0
        demarrage.retirer_cle(essai.dossier, "colibri")
        with KalanEngine.local(fichier) as kalan:
            assert refus(kalan.etat) == Code.CLE_REFUSEE
    with pytest.raises(ServiceInjoignable):
        KalanEngine.local(tmp_path / "absent.json")


@pytest.mark.parametrize("adresse", ["http://192.0.2.1:8460", "ftp://localhost", "localhost:8460"])
def test_le_client_refuse_une_adresse_sans_chiffrement(adresse: str) -> None:
    with pytest.raises(ValueError):
        KalanEngine(adresse, "cle")


def test_deux_conteneurs_de_la_meme_machine(tmp_path: Path) -> None:
    fichier = tmp_path / "connexion.json"
    demarrage.creer_cle(tmp_path / "s", "colibri", fichier, "http://kalan:8460", True)
    KalanEngine.local(fichier).__exit__(None, None, None)
    demarrage.creer_cle(tmp_path / "s", "autre", tmp_path / "b.json", "http://kalan:8460")
    with pytest.raises(ValueError):
        KalanEngine.local(tmp_path / "b.json")


def test_ecoute_sur_le_reseau_sans_certificat_refusee(tmp_path: Path) -> None:
    service = demarrage.preparer(tmp_path, "cpu_8go")
    with pytest.raises(demarrage.ReglageRefuse):
        demarrage.servir(service, "0.0.0.0")


def test_un_seul_service_par_dossier(tmp_path: Path) -> None:
    verrou = demarrage._seul(tmp_path)
    with pytest.raises(demarrage.ReglageRefuse):
        demarrage._seul(tmp_path)
    verrou.close()
    demarrage._seul(tmp_path).close()


def test_memes_resultats_que_l_appel_direct(tmp_path: Path, moteur: Kalan) -> None:
    """Le chemin par le service ne change ni un champ, ni une place, ni un score."""
    with lancer(tmp_path / "s", Imprime) as essai:
        kalan = essai.client()
        for nom, cas in corpus.CAS.items():
            if cas.scan and nom != next(n for n, c in corpus.CAS.items() if c.scan):
                continue
            pages: list[Any] = [fabrique.scan(p) for p in cas.pages] if cas.scan else cas.pages
            chemin = fabrique.pdf(tmp_path / f"{nom}.pdf", pages)
            attendu = chaine.analyser(moteur.lire(chemin), corpus.TYPES)
            resultat = kalan.lire(chemin, corpus.TYPES)
            assert resultat.document == attendu, nom
            assert "lecture" in resultat.durees_ms


def test_evaluer_le_service(
    tmp_path: Path, moteur: Kalan, capsys: pytest.CaptureFixture[str]
) -> None:
    """Le service est noté comme l'appel direct : même jeu, mêmes nombres."""
    from kalan.commandes import principal

    jeu, types = tmp_path / "jeu", tmp_path / "types.json"
    jeu.mkdir()
    types.write_text(json.dumps([t.model_dump(mode="json") for t in corpus.TYPES]), "utf-8")
    lignes = ["FACTURE", "Facture n° F-100001", "Total TTC : 10,00"]
    for nom, numero in (("juste", "F-100001"), ("faux", "F-9")):
        fabrique.pdf(jeu / f"{nom}.pdf", [lignes])
        reponse = {"type": "facture", "champs": {"numero": numero}}
        (jeu / f"{nom}.pdf.json").write_text(json.dumps(reponse), "utf-8")
    commande = ["evaluer", str(jeu), "--types", str(types), "--json"]
    with lancer(tmp_path / "s", Imprime) as essai:
        connexion = tmp_path / "connexion.json"
        demarrage.creer_cle(essai.dossier, "evaluation", connexion, essai.adresse)
        assert principal([*commande, "--connexion", str(connexion)]) == 0
        [service] = json.loads(capsys.readouterr().out)
        assert principal([*commande, "--connexion", str(connexion), "--modele", "ab" * 32]) == 1
        assert "modèle" in capsys.readouterr().err
    assert principal(commande) == 0
    [direct] = json.loads(capsys.readouterr().out)
    assert (service["documents"], service["champs_exacts"]) == (2, 1)
    assert service | {"secondes": 0} == direct | {"secondes": 0}


def test_une_correction_aide_le_document_suivant(tmp_path: Path, moteur: Kalan) -> None:
    lignes = ["FACTURE", "Total TTC : 10,00", "Dossier suivi par Awa Essai", "Papier 60,00"]
    un = fabrique.pdf(tmp_path / "un.pdf", [lignes])
    lue = moteur.lire(un)
    places = {"client": [m.id for m in lue.pages[0].mots if m.texte in ("Awa", "Essai")]}
    correction = Correction(
        type="facture", pages=lue.pages, places=places, validee_le="2026-12-25T11:00:00Z"
    )
    with lancer(tmp_path / "s", Imprime) as essai:
        kalan = essai.client()

        def client() -> str | None:
            lu = kalan.lire(un, corpus.TYPES).document
            return next(c.modele for c in lu.champs if c.cle == "client")

        apprises = ("memoire", "placement")
        assert client() not in apprises
        kalan.corriger("c1", correction)
        assert client() in apprises
        kalan.retirer_correction("c1")
        assert client() not in apprises
        test = correction.model_copy(update={"jeu": "test"})
        assert refus(lambda: kalan.corriger("c2", test)) == Code.DEMANDE_INVALIDE


def test_profil_enregistre(tmp_path: Path) -> None:
    with lancer(tmp_path / "s", Imprime) as essai:
        kalan = essai.client()
        kalan.ranger_profil("factures", corpus.TYPES)
        assert kalan.profil("factures").types == corpus.TYPES
        chemin = fabrique.pdf(tmp_path / "a.pdf", next(iter(corpus.CAS.values())).pages)
        traitement: Traitement = kalan.declarer(Demande(cle="a", profil="factures"))
        kalan.envoyer(traitement.id, chemin)
        assert kalan.attendre(traitement.id).etat is Etat.TERMINE
        reconnu = kalan.resultat(traitement.id).document.type
        assert reconnu is not None and reconnu.valeur == "facture"


def test_aucun_appel_vers_internet(tmp_path: Path) -> None:
    chemin = fabrique.pdf(tmp_path / "a.pdf", [fabrique.scan(["FACTURE", "N° 100001"])])
    with lancer(tmp_path / "s", SansReseau) as essai:
        assert essai.client().lire(chemin, corpus.TYPES).document.pages[0].mots
        assert not (essai.dossier / "reseau").exists()


def test_le_manuscrit_passe_par_l_autre_file(tmp_path: Path) -> None:
    page = fabrique.scan(["FORMULAIRE", "Dossier : 100001", "Signataire :"])
    dessin = ImageDraw.Draw(page)
    for x in range(420, 800, 40):
        dessin.arc((x, 360, x + 50, 400), 0, 300, fill="black", width=4)
    chemin = fabrique.pdf(tmp_path / "a.pdf", [page])
    champs = [
        {"cle": "dossier", "nom": "Dossier", "genre": "numero", "libelles": ["Dossier"]},
        {"cle": "nom", "nom": "Nom", "libelles": ["Signataire"], "manuscrit": True},
    ]
    forme = {"code": "forme", "nom": "Formulaire", "titres": ["Formulaire"], "champs": champs}
    with lancer(tmp_path / "s", Imprime, manuscrit=True) as essai:
        kalan = essai.client()
        assert kalan.capacites().manuscrit
        resultat = kalan.lire(chemin, [TypeAttendu.model_validate(forme)])
    lus = {c.cle: (c.valeur, c.modele) for c in resultat.document.champs}
    assert lus == {"dossier": ("100001", "regles"), "nom": ("Essai Marie", "faux")}
    assert {"lecture", "analyse", "manuscrit"} == set(resultat.durees_ms)
    assert "Le document contient du manuscrit" in [d.message for d in resultat.doutes]


RELIRE = Options(second_lecteur="si_doute")


def test_le_second_lecteur_aide_seulement_un_document_douteux(tmp_path: Path) -> None:
    numero = {"cle": "numero", "nom": "Numéro de facture", "genre": "numero", "obligatoire": True}
    types = [
        TypeAttendu.model_validate(
            {"code": "f", "nom": "F", "titres": ["Facture"], "champs": [numero]}
        )
    ]
    sur = TypeAttendu.model_validate(
        {"code": "f", "nom": "F", "titres": ["Facture"], "champs": [numero | {"libelles": ["N°"]}]}
    )
    pages = {"a": ["FACTURE", "N° FA-1"], "b": ["FACTURE", "N° FA-1", "sans second"]}
    a, b = (fabrique.pdf(tmp_path / f"{nom}.pdf", [p]) for nom, p in pages.items())
    with lancer(tmp_path / "s", Imprime, second=True) as essai:
        kalan = essai.client()
        assert kalan.capacites().second_lecteur
        relu = kalan.lire(a, types, options=RELIRE)
        assert relu.document.champs[0].modele == "relecture"
        assert "second_lecteur" in relu.durees_ms
        assert "second_lecteur" not in kalan.lire(a, [sur], options=RELIRE).durees_ms
        assert "second_lecteur" not in kalan.lire(a, types).durees_ms
        # Sans lui, le document est rendu quand même.
        seul = kalan.lire(b, types, options=RELIRE).document
        assert seul.champs[0].valeur is None
        assert seul.avertissements == [ABSENT]


def test_controles_laisses_a_l_application(tmp_path: Path) -> None:
    chemin = fabrique.pdf(tmp_path / "a.pdf", [["FACTURE", "Papier"]])
    champ = {"cle": "numero", "nom": "Numéro", "libelles": ["N°"], "obligatoire": True}
    attendu = TypeAttendu.model_validate(
        {"code": "f", "nom": "F", "titres": ["Facture"], "champs": [champ]}
    )
    with lancer(tmp_path / "s", Imprime) as essai:
        kalan = essai.client()
        assert kalan.lire(chemin, [attendu]).document.controles
        assert not kalan.lire(
            chemin, [attendu], options=Options(controles=False)
        ).document.controles


def test_service_tue_puis_relance(tmp_path: Path) -> None:
    """Coupure de courant : le vrai programme est tué sans pouvoir rien ranger."""
    dossier, connexion = tmp_path / "s", tmp_path / "connexion.json"
    with socket.socket() as prise:
        prise.bind(("127.0.0.1", 0))
        port = prise.getsockname()[1]
    demarrage.creer_cle(dossier, "colibri", connexion, f"http://127.0.0.1:{port}")
    commande = [sys.executable, "-m", "kalan.commandes", "servir", "--dossier", str(dossier)]
    commande += ["--port", str(port), "--profil", "cpu_8go"]
    chemin = fabrique.pdf(tmp_path / "a.pdf", [fabrique.scan()] * 3)
    kalan = KalanEngine.local(connexion)

    def ouvrir() -> subprocess.Popen[bytes]:
        lance = subprocess.Popen(commande, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        attendre(kalan.sante)
        return lance

    service = ouvrir()
    try:
        id_ = kalan.declarer(Demande(cle="a", types=corpus.TYPES)).id
        kalan.envoyer(id_, chemin)
        attendre(lambda: kalan.suivre(id_).pages_lues)
        enfants = psutil.Process(service.pid).children(recursive=True)
        service.kill()
        service.wait()
        kalan.fermer()
        # Un lecteur orphelin s'arrête seul, dès qu'il veut répondre.
        assert not psutil.wait_procs(enfants, 30)[1]
        service = ouvrir()
        fini = kalan.attendre(id_)
        assert (fini.etat, fini.essai, fini.pages) == (Etat.TERMINE, 2, 3)
        assert not list((dossier / "travail").iterdir())
    finally:
        for processus in [*psutil.Process(service.pid).children(recursive=True), service]:
            processus.kill()
        service.wait()


def test_schema_public_inchange() -> None:
    """Après un changement voulu : `PYTHONPATH=tests python tests/test_service.py`."""
    assert json.loads(SCHEMA.read_text(encoding="utf-8")) == _schema()


def _schema() -> Any:
    with tempfile.TemporaryDirectory() as dossier:
        return creer(demarrage.preparer(Path(dossier), "cpu_8go")).openapi()


if __name__ == "__main__":
    texte = json.dumps(_schema(), ensure_ascii=False, indent=1, sort_keys=True)
    SCHEMA.write_text(texte + "\n", encoding="utf-8")
