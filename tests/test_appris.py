"""Modèles appris : découpage, rapprochement avec les règles, entraînement réel d'un petit."""

import random
from pathlib import Path

import numpy as np
import pytest
from test_analyse import champ, page

from kalan import analyse, appris
from kalan.appris.decoupage import decouper, entrees
from kalan.appris.donnees import Carte, Exemple, etiqueter, toutes
from kalan.modeles import Document, Page
from kalan.types import TypeAttendu

TYPES = [
    TypeAttendu.model_validate(
        {
            "code": "type_1",
            "nom": "Avis",
            "titres": ["Avis"],
            "champs": [
                champ("contrat", "numero", "Contrat n°"),
                champ("solde", "montant", "Solde"),
            ],
        }
    ),
    TypeAttendu.model_validate({"code": "type_2", "nom": "Lettre", "titres": ["Lettre"]}),
]
CARTE = Carte(
    nom="essai", jeu=1, types=["type_1"], etiquettes=["O"], longueur=12, debut=0, fin=2, vide=1
)


def exemple(contrat: str, solde: str) -> Exemple:
    p = page("COURRIER AUTOMATIQUE", f"votre dossier {contrat} chez nous", f"il reste {solde}")
    places = {
        "contrat": [m.id for m in p.mots if m.texte == contrat],
        "solde": [m.id for m in p.mots if m.texte == solde],
    }
    return Exemple(type="type_1", pages=[p], places=places)


def test_decoupage_sans_perte() -> None:
    p = page("un deux trois quatre cinq six sept huit neuf dix onze douze")
    signes = [[10 + i] * 2 for i in range(len(p.mots))]
    morceaux = decouper(p, signes, CARTE)
    assert {rang for m in morceaux for rang in m.mots} == set(range(len(p.mots)))
    assert all(len(m.signes) <= CARTE.longueur for m in morceaux)
    assert set(morceaux[0].mots) & set(morceaux[1].mots), "Deux morceaux se recouvrent"
    pretes = entrees(morceaux, CARTE)
    assert pretes["cadres"].shape == (*pretes["signes"].shape, 4)
    assert pretes["masque"].sum() == sum(len(m.signes) for m in morceaux)
    assert decouper(page(), [], CARTE) == []


def test_un_mot_enorme_est_coupe() -> None:
    p = page("a b")
    morceaux = decouper(p, [[5] * 50, [6]], CARTE)
    assert {rang for m in morceaux for rang in m.mots} == {0, 1}
    assert all(len(m.signes) <= CARTE.longueur for m in morceaux)


def test_etiquettes() -> None:
    e = exemple("100001", "50,00")
    assert toutes([e])[:3] == ["O", "B-type_1/contrat", "I-type_1/contrat"]
    assert [x for x in etiqueter(e.pages[0], e) if x != "O"] == [
        "B-type_1/contrat",
        "B-type_1/solde",
    ]


def test_dossier_illisible(tmp_path: Path) -> None:
    with pytest.raises(appris.ModeleIllisible):
        appris.charger(tmp_path)


@pytest.fixture(scope="module")
def depart(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, list[Exemple]]:
    """Un vrai LiLT minuscule, tiré au hasard, et ses exemples."""
    pytest.importorskip("torch")
    from tokenizers import Tokenizer, models, normalizers, pre_tokenizers, trainers
    from transformers import LiltConfig, LiltModel

    hasard = random.Random(1)
    exemples = [
        exemple(str(hasard.randint(100000, 999999)), f"{hasard.randint(10, 99)},00")
        for _ in range(24)
    ]
    dossier = tmp_path_factory.mktemp("depart")
    decoupeur = Tokenizer(models.BPE(unk_token="<unk>"))
    decoupeur.normalizer = normalizers.Lowercase()
    decoupeur.pre_tokenizer = pre_tokenizers.Digits(individual_digits=True)
    textes = [m.texte for e in exemples for p in e.pages for m in p.mots]
    speciaux = ["<s>", "<pad>", "</s>", "<unk>"]
    decoupeur.train_from_iterator(
        textes, trainers.BpeTrainer(vocab_size=200, special_tokens=speciaux)
    )
    config = LiltConfig(
        vocab_size=decoupeur.get_vocab_size(),
        hidden_size=48,
        num_hidden_layers=2,
        num_attention_heads=4,
        intermediate_size=96,
        max_position_embeddings=130,
        bos_token_id=0,
        pad_token_id=1,
        eos_token_id=2,
        hidden_dropout_prob=0.0,
        attention_probs_dropout_prob=0.0,
    )
    LiltModel(config).save_pretrained(dossier)
    decoupeur.save(str(dossier / "tokenizer.json"))
    return dossier, exemples


@pytest.fixture(scope="module")
def petit(
    tmp_path_factory: pytest.TempPathFactory, depart: tuple[Path, list[Exemple]]
) -> appris.ModeleAppris:
    """Entraîné ici. Il ne mesure aucune qualité."""
    from kalan.appris.entrainement import Reglages, entrainer

    dossier, (base, exemples) = tmp_path_factory.mktemp("modele"), depart
    reglages = Reglages(epoques=25, lot=8, pas=3e-3)
    erreurs: list[float] = []
    temoins: list[float] = []

    def suivre(_: int, erreur: float, validation: float | None) -> None:
        erreurs.append(erreur)
        assert validation is not None
        temoins.append(validation)

    # Un type jamais appris est écarté de la validation, au lieu de tout arrêter.
    autre = exemple("123456", "10,00").model_copy(update={"type": "jamais_vu"})
    validation = [exemple("654321", "20,00"), autre]
    entrainer(exemples, base, dossier / "sortie", "essai-1", 1, reglages, suivre, validation)
    assert erreurs[-1] < erreurs[0] / 5
    assert len(temoins) == reglages.epoques
    return appris.charger(dossier / "sortie")


def lire(p: Page, modele: appris.ModeleAppris | None) -> Document:
    return analyse.analyser(
        Document(document="x", pages=[p]),
        TYPES,
        classeur=modele.classeur() if modele else None,
        extracteur=modele.extracteur() if modele else None,
    )


def test_le_modele_trouve_ce_que_les_regles_ne_voient_pas(petit: appris.ModeleAppris) -> None:
    [p] = exemple("123456", "70,00").pages
    assert lire(p, None).type.valeur is None  # type: ignore[union-attr]
    lu = lire(p, petit)
    assert lu.type and (lu.type.valeur, lu.type.modele) == ("type_1", "essai-1")
    champs = {c.cle: c for c in lu.champs}
    assert (champs["contrat"].valeur, champs["solde"].valeur) == ("123456", "70.00")
    assert champs["contrat"].modele == "essai-1"
    assert 0 < (champs["contrat"].score or 0) <= 1


def test_desaccord_signale(petit: appris.ModeleAppris) -> None:
    """Le modèle et les règles lisent deux numéros différents : une personne tranche."""
    p = page(
        "COURRIER AUTOMATIQUE",
        "votre dossier 123456 chez nous",
        "il reste 70,00",
        "",
        "AVIS",
        "",
        "Contrat n° : 777777",
    )
    lu = lire(p, petit)
    contrat = next(c for c in lu.champs if c.cle == "contrat")
    if contrat.raison is None:
        assert contrat.valeur == "777777"
    else:
        assert (contrat.raison, contrat.score) == (appris.DESACCORD, 0.5)


def test_plusieurs_pages_et_page_vide(petit: appris.ModeleAppris) -> None:
    [p] = exemple("123456", "70,00").pages
    vide = Page(numero=2, largeur=600, hauteur=800)
    assert lire(p.model_copy(), petit).champs
    document = Document(document="x", pages=[vide, p])
    lu = analyse.analyser(document, TYPES, extracteur=petit.extracteur(), type_impose="type_1")
    assert lu.champs[0].valeur == "123456"
    seule = analyse.analyser(Document(document="x", pages=[vide]), TYPES, classeur=petit.classeur())
    assert seule.type and seule.type.valeur is None


def test_le_meilleur_passage_est_garde(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, depart: tuple[Path, list[Exemple]]
) -> None:
    """Le deuxième passage est jugé le meilleur : le modèle est le même qu'arrêté là."""
    from kalan.appris import entrainement
    from kalan.appris.entrainement import Reglages, entrainer
    from kalan.appris.modele import ModeleOnnx

    base, exemples = depart[0], depart[1][:8]
    entrainer(exemples, base, tmp_path / "deux", "x", 1, Reglages(epoques=2, lot=4))
    notes = iter([3.0, 1.0, 2.0, 4.0])
    monkeypatch.setattr(entrainement, "_juger", lambda *_: next(notes))
    reglages = Reglages(epoques=4, lot=4)
    entrainer(exemples, base, tmp_path / "quatre", "x", 1, reglages, validation=exemples[:1])
    entrainer(exemples, base, tmp_path / "dernier", "x", 1, reglages)
    page = exemples[0].pages[0]
    deux, quatre, dernier = (
        ModeleOnnx(tmp_path / nom).lire([page]).mots[page.numero]
        for nom in ("deux", "quatre", "dernier")
    )
    assert np.allclose(deux, quatre, atol=1e-5)
    assert not np.allclose(deux, dernier, atol=1e-5)


def test_sans_exemple(tmp_path: Path) -> None:
    pytest.importorskip("torch")
    from kalan.appris.entrainement import entrainer

    with pytest.raises(ValueError, match="Aucun exemple"):
        entrainer([], tmp_path, tmp_path / "x", "x", 1)


def test_notes_en_parts() -> None:
    from kalan.appris.modele import _parts

    assert np.allclose(_parts(np.array([[1000.0, 1000.0]], np.float32)), 0.5)


def test_commande_entrainer(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    from kalan.commandes import principal

    (tmp_path / "entrainement.jsonl").write_text("{abîmé 100001}\n", encoding="utf-8")
    (tmp_path / "jeu.json").write_text('{"numero": 1}', encoding="utf-8")
    options = ["--depart", str(tmp_path), "--nom", "x", "--sortie"]
    assert principal(["entrainer", str(tmp_path), *options, str(tmp_path)]) == 1
    assert principal(["entrainer", str(tmp_path), *options, str(tmp_path / "s")]) == 1
    assert "100001" not in capsys.readouterr().err
