"""Type, champs et contrôles, sur des pages fabriquées. Aucun modèle n'est chargé."""

import json
import subprocess
import sys
import time
from pathlib import Path

import pytest
from pydantic import ValidationError

from kalan import analyse
from kalan.commandes import principal
from kalan.controle import doutes, script
from kalan.controle.regles import Contexte, controler, prouves
from kalan.erreurs import CodeErreur
from kalan.evaluation import Reponse, evaluer
from kalan.extraction.regles import ESPACE_PERDUE, isoler
from kalan.modeles import Document, ErreurPage, Mot, Page
from kalan.types import Script, TypeAttendu
from kalan.valeurs import GenreChamp


def page(*lignes: str, numero: int = 1, score: float = 0.99, langue: str | None = "fr") -> Page:
    """Une ligne de texte tous les 4 %. Chaque signe occupe 1 % de la largeur."""
    mots = []
    for rang, ligne in enumerate(lignes):
        haut, debut = 0.05 + rang * 0.04, 0
        for morceau in ligne.split(" "):
            if morceau:
                place = (debut / 100, haut, (debut + len(morceau)) / 100, haut + 0.02)
                id_ = f"p{numero}m{len(mots) + 1}"
                mots.append(Mot(id=id_, texte=morceau, position=place, score=score))
            debut += len(morceau) + 1
    return Page(numero=numero, largeur=600, hauteur=800, langue=langue, source="ocr", mots=mots)


def douter(document: Document, attendu: TypeAttendu | None) -> list[str]:
    return [d.message for d in doutes.chercher(document, attendu)]


def champ(cle: str, genre: str, *libelles: str, **autres: object) -> dict[str, object]:
    return {"cle": cle, "nom": cle, "genre": genre, "libelles": list(libelles), **autres}


FACTURE = TypeAttendu.model_validate(
    {
        "code": "facture",
        "nom": "Facture",
        "titres": ["Facture", "Invoice"],
        "mots": ["total TTC", "TVA"],
        "champs": [
            champ("numero", "numero", "Facture n°", "Invoice number", obligatoire=True),
            champ("date", "date", "Date"),
            champ("echeance", "date", "Date d'échéance"),
            champ("ht", "montant", "Total HT"),
            champ("tva", "montant", "TVA"),
            champ("ttc", "montant", "Total TTC"),
            champ("client", "texte", "Client"),
        ],
        "controles": [
            {"regle": "calcul", "plus": ["ht", "tva"], "total": "ttc", "tolerance": "0.01"},
            {"regle": "plage", "champ": "echeance", "apres": "date"},
        ],
    }
)
PRET = TypeAttendu.model_validate(
    {"code": "pret", "nom": "Prêt", "titres": ["Demande de crédit"], "mots": ["emprunteur"]}
)
TYPES = [FACTURE, PRET]
PAGE = page(
    "FACTURE",
    "Facture n° : F-2026/0042          Date : 24/12/2026",
    "Client : Société Essai",
    "Date d'échéance : 24 janvier 2027",
    "Total HT          1 500 000,00",
    "TVA               270 000,00",
    "Total TTC         1 770 000,00 F CFA",
)
ATTENDU = {
    "numero": "F-2026/0042",
    "date": "2026-12-24",
    "echeance": "2027-01-24",
    "ht": "1500000.00",
    "tva": "270000.00",
    "ttc": "1770000.00",
    "client": "Société Essai",
}


def lire(*pages: Page, types: list[TypeAttendu] = TYPES) -> Document:
    return analyse.analyser(Document(document="essai", pages=list(pages)), types)


def valeurs(document: Document) -> dict[str, str | None]:
    return {c.cle: c.valeur for c in document.champs}


def seul(genre: str, *lignes: str, **autres: object) -> tuple[str | None, str | None]:
    langue = autres.pop("langue", "fr")
    attendu = {"code": "x", "nom": "x", "champs": [champ("a", genre, "Valeur", **autres)]}
    document = analyse.analyser(
        Document(document="x", pages=[page(*lignes, langue=langue)]),  # type: ignore[arg-type]
        [TypeAttendu.model_validate(attendu)],
        "x",
    )
    return document.champs[0].valeur, document.champs[0].raison


# Classement et extraction


def test_facture_complete() -> None:
    document = lire(PAGE)
    assert document.type and document.type.valeur == "facture"
    assert valeurs(document) == ATTENDU
    assert document.controles == []
    assert douter(document, FACTURE) == []
    numero = document.champs[0]
    assert numero.texte_lu == "F-2026/0042"
    assert numero.modele == "regles"
    lus = {m.id: m.texte for m in PAGE.mots}
    assert [lus[m] for m in numero.mots] == ["F-2026/0042"]


def test_type_inconnu_ou_hesitant() -> None:
    document = lire(page("Bonjour"))
    assert document.type and document.type.valeur is None
    assert douter(document, None) == ["Type de document non reconnu"]
    hesitant = lire(page("Facture", "Demande de crédit"))
    assert hesitant.type and hesitant.type.score == 0.5
    assert "Type à confirmer" in douter(hesitant, FACTURE)[0]


def test_titre_mal_lu() -> None:
    document = lire(page("DEMANDE DE CREDLT"))
    assert document.type and document.type.valeur == "pret"


def test_champ_absent_reste_vide_avec_une_raison() -> None:
    document = lire(page("FACTURE", "Date :", "Merci"))
    par_cle = {c.cle: c for c in document.champs}
    assert par_cle["numero"].valeur is None
    assert par_cle["numero"].raison == "Libellé introuvable"
    assert par_cle["date"].raison == "Aucune valeur près du libellé"
    assert "numero : Libellé introuvable" in douter(document, FACTURE)


def test_valeur_sous_le_libelle() -> None:
    lignes = ("Nom                 Valeur", "Awa Essai           100001")
    assert seul("numero", *lignes) == ("100001", None)


def test_la_valeur_d_une_autre_colonne_n_est_pas_prise() -> None:
    assert seul("numero", "Valeur                         Autre 200002")[0] is None
    assert seul("numero", "Valeur :", "                              200002")[0] is None


def test_plusieurs_valeurs_possibles() -> None:
    valeur, raison = seul("numero", "Valeur : 100001", "Valeur : 100002")
    assert valeur in ("100001", "100002")
    assert raison == "Plusieurs valeurs possibles dans le document"
    assert seul("numero", "Valeur : 100001", "Valeur : 100001") == ("100001", None)


@pytest.mark.parametrize(
    ("genre", "ligne", "attendu"),
    [
        ("montant", "Valeur : 1.500.000 F CFA", "1500000"),
        ("montant", "Valeur : 1,234.56", "1234.56"),
        ("montant", "Valeur 18 % 270 000", "270000"),
        ("montant", "Valeur -12,50 EUR", "-12.50"),
        ("montant", "Valeur : 1,234", None),
        ("date", "Valeur : 1er mars 2026", "2026-03-01"),
        ("date", "Valeur : 2026-03-01", "2026-03-01"),
        ("date", "Valeur : 31/02/2026", None),
        ("oui_non", "Valeur : Oui", "oui"),
        ("oui_non", "Valeur : Oui  Non", None),
        ("numero", "Valeur : 0012 AB", "0012"),
        ("numero", "Valeur : inconnu", None),
    ],
)
def test_genres(genre: str, ligne: str, attendu: str | None) -> None:
    assert seul(genre, ligne)[0] == attendu


@pytest.mark.parametrize(
    ("genre", "ligne", "attendu"),
    [
        ("montant", "Valeur (20%)          200,00 €", "200.00"),
        ("montant", "Valeur (20 %)          200,00", "200.00"),
        ("montant", "Valeur 20 %          200,00", "200.00"),
        ("montant", "Valeur (20,00 %) :          200,00", "200.00"),
        ("montant", "Valeur (20%) : 200,00", "200.00"),
        ("montant", "Valeur (20%)", None),
        # La base ou la taxe : le libellé seul ne le dit pas.
        ("montant", "Valeur (20%)          1000,00          200,00", None),
        # Pour un autre genre, le taux est peut-être la valeur cherchée.
        ("numero", "Valeur (20%)          40", "20"),
        ("texte", "Valeur 20 %", "20 %"),
    ],
)
def test_un_taux_apres_le_libelle(genre: str, ligne: str, attendu: str | None) -> None:
    """« TVA (20%)     200,00 » : le taux fait partie du libellé, pas de la valeur."""
    assert seul(genre, ligne)[0] == attendu


@pytest.mark.parametrize(
    ("libelle", "ligne", "attendu"),
    [
        ("TVA (20%)", "TVA (20%)          200,00", "200.00"),
        ("TVA 20 %", "TVA 20 % :          200,00", "200.00"),
        # « TVA % » annonce un taux : 20,00 n'est pas la taxe.
        ("TVA", "TVA %          20,00", None),
    ],
)
def test_un_taux_dans_le_libelle(libelle: str, ligne: str, attendu: str | None) -> None:
    type_ = TypeAttendu.model_validate(
        {"code": "f", "nom": "F", "champs": [champ("tva", "montant", libelle)]}
    )
    document = analyse.analyser(Document(document="x", pages=[page(ligne)]), [type_], "f")
    assert document.champs[0].valeur == attendu


def test_forme_et_liste() -> None:
    assert seul("numero", "Valeur : code 01234", forme="^[0-9]{5}$")[0] == "01234"
    assert seul("numero", "Valeur : 123", forme="^[0-9]{5}$") == (
        None,
        "La valeur lue n'a pas la forme attendue",
    )
    assert seul("liste", "Valeur : ABIDJAN Plateau", options=["Abidjan", "Bouaké"])[0] == "Abidjan"


def test_date_anglaise_ambigue() -> None:
    valeur, raison = seul("date", "Valeur : 03/04/2026", langue="en")
    assert valeur == "2026-04-03"
    assert raison and "ambiguë" in raison
    assert seul("date", "Valeur : 12/24/2026", langue="en") == ("2026-12-24", None)
    assert seul("date", "Valeur : 03/04/2026") == ("2026-04-03", None)


def test_score_de_la_lecture() -> None:
    incertaine = page(*("FACTURE", "Facture n° : F-1"), score=0.6)
    document = lire(incertaine)
    assert document.champs[0].score == 0.6
    assert "numero : lecture peu sûre" in douter(document, FACTURE)


def test_expression_sans_fin_abandonnee() -> None:
    debut = time.monotonic()
    valeur, _ = seul("texte", "Valeur : " + "a" * 60 + "!", forme="(a|a|aa)+b$")
    assert valeur is None
    assert time.monotonic() - debut < 3


def test_page_illisible_est_un_doute() -> None:
    mauvaise = Page(
        numero=2,
        largeur=1,
        hauteur=1,
        erreur=ErreurPage(code=CodeErreur.PAGE_ILLISIBLE, message="Scan trop flou"),
    )
    assert "Page 2 : Scan trop flou" in douter(lire(PAGE, mauvaise), FACTURE)


def test_type_toujours_verifie() -> None:
    kyc = FACTURE.model_copy(update={"toujours_verifier": True})
    assert douter(lire(PAGE), kyc) == ["Ce type est toujours vérifié par une personne"]


# Contrôles


def messages(valeurs: dict[str, str], *regles: dict[str, object], **contexte: object) -> list[str]:
    genres = {"a": "montant", "b": "montant", "t": "montant", "d": "date", "e": "date"}
    attendu = TypeAttendu.model_validate(
        {
            "code": "x",
            "nom": "x",
            "champs": [champ(c, g) for c, g in genres.items()],
            "controles": list(regles),
        }
    )
    bilan = controler(attendu, valeurs, Contexte(**contexte))  # type: ignore[arg-type]
    return [c.message for c in bilan.controles]


def test_calcul_exact() -> None:
    regle = {"regle": "calcul", "plus": ["a", "b"], "total": "t"}
    assert messages({"a": "0.1", "b": "0.2", "t": "0.3"}, regle) == []
    assert messages({"a": "0.1", "b": "0.2", "t": "0.31"}, regle) == [
        "t : le calcul donne un écart de -0.01"
    ]
    assert messages({"a": "0.1", "t": "5"}, regle) == [], "Un champ vide n'est pas un zéro"


def test_plage() -> None:
    regle = {"regle": "plage", "champ": "e", "apres": "d", "mini": "2020-01-01"}
    assert messages({"d": "2026-01-01", "e": "2026-01-02"}, regle) == []
    assert messages({"d": "2026-01-01", "e": "2026-01-01"}, regle) == [
        "e : la valeur doit suivre « d »"
    ]
    assert "inférieure" in messages({"e": "2019-01-01"}, regle)[0]
    assert (
        "supérieure" in messages({"a": "10.5"}, {"regle": "plage", "champ": "a", "maxi": "10"})[0]
    )


def test_dossier_et_doublon() -> None:
    comparaison = {"regle": "comparaison", "champ": "a"}
    doublon = {"regle": "doublon", "champ": "a", "gravite": "avertissement", "message": "Déjà vu"}
    assert messages({"a": "1"}, comparaison, dossier={"a": ["1", ""]}) == []
    assert len(messages({"a": "1"}, comparaison, dossier={"a": ["2"]})) == 1
    assert messages({"a": "1"}, doublon, doublons={"a"}) == ["Déjà vu"]


def test_regle_mal_ecrite_refusee() -> None:
    with pytest.raises(ValidationError):
        messages({}, {"regle": "forme", "champ": "a", "motif": "("})


# Scripts


def lancer(code: str, champs: dict[str, str] | None = None) -> script.Reponse:
    return script.executer([Script(nom="Essai", code=code)], champs or {})[0]


def test_script_de_la_specification() -> None:
    code = """
    const valider = ({ champs }) => {
      const { date_mep, date_ech, type_dossier } = champs;
      if (!date_mep || !date_ech) return { ok: false, message: 'Date manquante' };
      const annees = (new Date(date_ech) - new Date(date_mep)) / (365.25 * 24 * 3600 * 1000);
      if (annees <= 0) return { ok: false, message: `L'échéance doit suivre la mise en place` };
      if (type_dossier.endsWith('MT') && annees > 7) {
        return { ok: false, message: 'Durée trop longue', gravite: 'avertissement' };
      }
      return { ok: true };
    };"""
    dates = {"date_mep": "2026-01-01", "date_ech": "2036-01-01", "type_dossier": "PRET MT"}
    assert lancer(code, dates).gravite == "avertissement"
    assert lancer(code, dates | {"date_ech": "2027-01-01"}).ok
    assert not lancer(code, dates).panne
    assert lancer("const autre = 1;").panne
    assert lancer(code, dates | {"date_ech": "2025-01-01"}).message == (
        "L'échéance doit suivre la mise en place"
    )


@pytest.mark.parametrize(
    ("code", "morceau"),
    [
        ("while (true) {}", "temps"),
        ("const valider = () => { while (true) {} }", "temps"),
        (
            "const valider = () => { const a = []; while (true) a.push(new Array(1e5).fill(1.5)) }",
            "",
        ),
        ("const valider = () => { throw new Error('zut') }", "zut"),
        ("const valider = (", "mal écrit"),
        ("const autre = 1", "erreur"),
        ("const valider = () => 1", "valable"),
        ("const valider = () => ({ ok: 'oui' })", "valable"),
        ("const valider = async () => ({ ok: true })", "valable"),
        ("const valider = () => ({ ok: true, message: 'x'.repeat(200000) })", "valable"),
    ],
)
def test_script_en_panne_bloque_le_document(code: str, morceau: str) -> None:
    debut = time.monotonic()
    reponse = lancer(code)
    assert (reponse.ok, reponse.gravite) == (False, "bloquant")
    assert reponse.message and morceau in reponse.message
    assert time.monotonic() - debut < 20


def test_un_script_en_panne_n_empeche_pas_le_suivant() -> None:
    bon = Script(nom="Bon", code="const valider = () => ({ ok: true })")
    mauvais = Script(nom="Mauvais", code="while (true) {}")
    assert [r.ok for r in script.executer([mauvais, bon], {})] == [False, True]


def test_script_sans_fichier_ni_reseau() -> None:
    noms = "require process fetch XMLHttpRequest WebSocket Deno Bun os std print load read"
    test = " + ".join(f"(typeof {n} === 'undefined' ? '' : '{n} ')" for n in noms.split())
    assert lancer(f"const valider = () => ({{ ok: true, message: {test} }})").message == ""
    importe = "const valider = () => import('fs').then(() => ({ ok: true }))"
    assert not lancer(importe).ok


def test_valeur_piegee_ne_devient_pas_du_code() -> None:
    piege = '"}); throw 1; (`${1}`\u2028</script>'
    code = "const valider = ({ champs }) => ({ ok: true, message: champs.x })"
    assert lancer(code, {"x": piege}).message == piege


def test_montants_exacts_en_javascript() -> None:
    code = """const valider = ({ champs: { a, b } }) => ({ ok: true, message: [
      montant.plus(a, b), montant.moins(a, b), montant.fois(a, b), montant.comparer(a, b),
    ].join(' ') })"""
    assert lancer(code, {"a": "0.1", "b": "0.20"}).message == "0.30 -0.10 0.020 -1"


def test_script_modifie_seulement_les_champs_permis() -> None:
    code = "const valider = () => ({ ok: true, valeurs: { numero: ' X-1 ', client: 'Autre' } })"
    regle = Script(nom="Correction", code=code, modifiables=["numero"])
    attendu = FACTURE.model_copy(update={"controles": [regle]})
    document = lire(PAGE, types=[attendu])
    lus = {c.cle: c for c in document.champs}
    assert (lus["numero"].valeur, lus["numero"].origine) == ("X-1", "script")
    assert lus["numero"].texte_lu == "F-2026/0042", "Le texte lu reste visible"
    assert lus["client"].valeur == "Société Essai"
    assert "n'a pas le droit" in document.controles[0].message


# Mesure et commandes


def test_mesure_les_erreurs_invisibles() -> None:
    pages = {"bon": PAGE, "faux": PAGE, "vide": page("FACTURE")}
    exemples = [
        ("bon", Reponse(type="facture", champs=ATTENDU)),
        ("faux", Reponse(type="facture", champs=ATTENDU | {"client": "Autre nom"})),
        ("vide", Reponse(type="facture", champs={"numero": "", "date": ""})),
    ]
    lus = [(Document(document=nom, pages=[pages[nom]]), reponse) for nom, reponse in exemples]
    mesure = evaluer(lus, TYPES)[0]
    assert (mesure.documents, mesure.types_exacts) == (3, 3)
    assert (mesure.champs, mesure.champs_exacts) == (16, 15)
    assert (mesure.sans_intervention, mesure.erreurs_invisibles) == (2, 1)
    client = next(c for c in mesure.par_champ if c.cle == "client")
    assert (client.exacts, client.total) == (1, 2)


def test_commandes(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from fabrique import pdf

    jeu = tmp_path / "jeu"
    jeu.mkdir()
    fichier = pdf(jeu / "un.pdf", [["FACTURE", "Facture n° : F-1", "Client : Essai"]])
    attendue = {"type": "facture", "champs": {"numero": "F-1", "client": "Essai"}}
    (jeu / "un.pdf.json").write_text(json.dumps(attendue), encoding="utf-8")
    types = tmp_path / "types.json"
    types.write_text(json.dumps([t.model_dump(mode="json") for t in TYPES]), encoding="utf-8")
    assert principal(["analyser", str(fichier), "--types", str(types)]) == 0
    sortie = capsys.readouterr().out
    assert "Type : facture" in sortie
    assert "numero : F-1" in sortie
    assert principal(["evaluer", str(jeu), "--types", str(types), "--json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["champs_exacts"] == 2


def test_controler_ne_charge_aucun_modele() -> None:
    """Le serveur contrôle une saisie sans charger l'OCR."""
    code = (
        "import sys, kalan.controle.regles, kalan.analyse;"
        "print([m for m in ('cv2', 'onnxruntime', 'openvino', 'rapidocr') if m in sys.modules])"
    )
    lu = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, check=True)
    assert lu.stdout.strip() == "[]"


@pytest.mark.parametrize(
    ("valeurs", "attendus"),
    [
        ({"ht": "100.00", "tva": "18.00", "ttc": "118.00"}, {"ht", "tva", "ttc"}),
        ({"ht": "100.00", "tva": "18.00", "ttc": "119.00"}, set()),
        ({"ht": "100.00", "ttc": "100.00"}, set()),
        ({"ht": "100.00", "tva": "0", "ttc": "100.00"}, set()),
    ],
)
def test_montants_prouves_par_le_calcul(valeurs: dict[str, str], attendus: set[str]) -> None:
    assert prouves(FACTURE, valeurs) == attendus


@pytest.mark.parametrize(
    ("lignes", "attendue"),
    [
        (("Date limite de paiement : 15/03/2027",), None),
        (("Date de livraison", "15/03/2027"), None),
        (("Date d'émission : 15/03/2027",), "2027-03-15"),
        (("Date limite : 15/03/2027", "Date : 01/02/2027"), "2027-02-01"),
    ],
)
def test_une_autre_date_n_est_pas_prise(lignes: tuple[str, ...], attendue: str | None) -> None:
    type_ = TypeAttendu.model_validate(
        {"code": "f", "nom": "F", "champs": [champ("date", "date", "Date")]}
    )
    lu = analyse.analyser(Document(document="x", pages=[page(*lignes)]), [type_], "f")
    assert lu.champs[0].valeur == attendue


def test_un_libelle_qui_nomme_une_echeance_la_trouve() -> None:
    type_ = TypeAttendu.model_validate(
        {"code": "f", "nom": "F", "champs": [champ("limite", "date", "Date")]}
    )
    lignes = page("Date limite de règlement : 15/03/2027")
    lu = analyse.analyser(Document(document="x", pages=[lignes]), [type_], "f")
    assert lu.champs[0].valeur is None, "« règlement » n'est pas dans le nom du champ"
    type_.champs[0].libelles.append("Date limite de règlement")
    lu = analyse.analyser(Document(document="x", pages=[lignes]), [type_], "f")
    assert lu.champs[0].valeur == "2027-03-15"


@pytest.mark.parametrize(
    ("lu", "attendu"), [("Pièce:A564-2", "A564-2"), ("N°N°9609", "9609"), ("FA-2026", "FA-2026")]
)
def test_libelle_colle_au_numero(lu: str, attendu: str) -> None:
    assert isoler(GenreChamp.NUMERO, lu) == attendu


def test_un_article_de_loi_n_est_pas_un_montant() -> None:
    type_ = TypeAttendu.model_validate(
        {"code": "f", "nom": "F", "champs": [champ("tva", "montant", "TVA")]}
    )
    lignes = page("TVA non applicable, art. 293 B du CGI")
    lu = analyse.analyser(Document(document="x", pages=[lignes]), [type_], "f")
    assert lu.champs[0].valeur is None


@pytest.mark.parametrize(
    ("ligne", "attendu"),
    [
        ("Client : Société Fictive", "Société Fictive"),
        ("Identifiant Client : ab100001-essai", None),
        ("Code client : 100001", None),
        ("Client n° 100001", None),
        ("Client Noël Essai", "Noël Essai"),
        ("Le client doit payer", None),
        ("Le client Awa Essai", "Awa Essai"),
        ("Client : ab-essai", "ab-essai"),
    ],
)
def test_l_identifiant_du_client_n_est_pas_son_nom(ligne: str, attendu: str | None) -> None:
    assert seul("texte", ligne, libelles=["Client"])[0] == attendu
    if attendu is None and "00001" in ligne:
        # Un champ qui demande cet identifiant le reçoit.
        nom = "Identifiant, code ou n° client"
        assert seul("texte", ligne, libelles=["Client"], nom=nom)[0]


def lues(*lignes: str) -> dict[str, str | None]:
    return {c.cle: c.valeur for c in lire(page("FACTURE", *lignes)).champs}


def test_le_signe_et_la_precision_du_libelle_sont_passes() -> None:
    lus = lues("Facture N° :        F-12", "Total TTC (FCFA)        1 180 006")
    assert (lus["numero"], lus["ttc"]) == ("F-12", "1180006")


def test_un_libelle_exact_passe_avant_un_libelle_mal_lu() -> None:
    attendu = TypeAttendu.model_validate(
        {
            "code": "facture",
            "nom": "F",
            "titres": ["Facture"],
            "champs": [champ("client", "texte", "Client", "Doit")],
        }
    )
    (lu,) = lire(page("FACTURE", "Doit : Société Essai", "Ciment gris"), types=[attendu]).champs
    assert lu.valeur == "Société Essai"


@pytest.mark.parametrize(
    "ligne", ["Le client", "Remis au client", "Client          Facture suivie par :"]
)
def test_une_signature_ou_une_phrase_n_annonce_pas_une_valeur(ligne: str) -> None:
    assert lues(ligne)["client"] is None
    assert lues("Le client", "Zz")["client"] is None


def test_le_nom_sous_son_titre_est_sur() -> None:
    (lu,) = [
        c for c in lire(page("FACTURE", "Client", "Société Essai")).champs if c.cle == "client"
    ]
    assert (lu.valeur, lu.raison) == ("Société Essai", None)
    assert (lu.score or 0) >= 0.9


@pytest.mark.parametrize("montant", ["1180 006", "1 180006"])
def test_un_montant_mal_espace_est_lu_en_entier(montant: str) -> None:
    (ttc,) = [c for c in lire(page("FACTURE", f"Total TTC {montant}")).champs if c.cle == "ttc"]
    assert (ttc.valeur, ttc.raison) == ("1180006", ESPACE_PERDUE)
