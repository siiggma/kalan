"""Entraîne LiLT sur un jeu de données, puis l'écrit au format ONNX.

Demande `kalan[entrainement]` et une machine adaptée. Le serveur du client n'en a pas besoin.
Rien n'est téléchargé : le modèle de départ est un dossier déjà présent sur cette machine.
"""

import random
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import torch
from tokenizers import Tokenizer
from torch import Tensor, nn
from transformers import LiltConfig, LiltModel

from kalan.appris.decoupage import Morceau, decouper, entrees
from kalan.appris.donnees import Carte, Exemple, etiqueter, toutes
from kalan.appris.modele import CARTE, MODELE, MOTS

_IGNORE = -100
_MOTS_DEPART = "tokenizer.json"


@dataclass(frozen=True)
class Reglages:
    epoques: int = 10
    lot: int = 4
    pas: float = 5e-5
    graine: int = 7
    longueur: int = 512


class Reseau(nn.Module):
    """Un seul passage donne le type de la page et l'étiquette de chaque signe."""

    def __init__(self, base: LiltModel, types: int, etiquettes: int) -> None:
        super().__init__()
        taille = base.config.hidden_size
        self.base = base
        self.types = nn.Linear(taille, types)
        self.mots = nn.Linear(taille, etiquettes)

    def forward(self, signes: Tensor, cadres: Tensor, masque: Tensor) -> tuple[Tensor, Tensor]:
        etats = self.base(input_ids=signes, bbox=cadres, attention_mask=masque).last_hidden_state
        return self.types(etats[:, 0]), self.mots(etats)


def entrainer(
    exemples: Sequence[Exemple],
    depart: Path,
    sortie: Path,
    nom: str,
    jeu: int,
    reglages: Reglages | None = None,
    suivre: Callable[[int, float], None] = lambda *_: None,
) -> Carte:
    """`sortie` ne doit pas exister : un modèle n'est jamais remplacé. `suivre` reçoit l'erreur."""
    reglages = reglages or Reglages()
    if not exemples:
        raise ValueError("Aucun exemple d'entraînement")
    sortie.mkdir(parents=True)
    torch.manual_seed(reglages.graine)
    hasard = random.Random(reglages.graine)
    config = LiltConfig.from_pretrained(depart, local_files_only=True)
    base = LiltModel.from_pretrained(
        depart, config=config, local_files_only=True, add_pooling_layer=False
    )
    decoupeur = Tokenizer.from_file(str(depart / _MOTS_DEPART))
    decoupeur.no_padding()
    decoupeur.no_truncation()
    carte = Carte(
        nom=nom,
        jeu=jeu,
        types=sorted({e.type for e in exemples}),
        etiquettes=toutes(exemples),
        # Les deux premières places de XLM-RoBERTa sont réservées.
        longueur=min(reglages.longueur, config.max_position_embeddings - 2),
        debut=config.bos_token_id,
        fin=config.eos_token_id,
        vide=config.pad_token_id,
    )
    morceaux = [m for e in exemples for m in _preparer(e, decoupeur, carte)]
    reseau = Reseau(base, len(carte.types), len(carte.etiquettes))
    machine = "cuda" if torch.cuda.is_available() else "cpu"
    reseau.to(machine).train()
    moteur = torch.optim.AdamW(reseau.parameters(), lr=reglages.pas)
    for epoque in range(1, reglages.epoques + 1):
        hasard.shuffle(morceaux)
        total = 0.0
        for i in range(0, len(morceaux), reglages.lot):
            perte = _erreur(reseau, morceaux[i : i + reglages.lot], carte, machine)
            moteur.zero_grad()
            perte.backward()
            nn.utils.clip_grad_norm_(reseau.parameters(), 1.0)
            moteur.step()
            total += perte.item()
        suivre(epoque, total * reglages.lot / len(morceaux))
    (sortie / MOTS).write_text(decoupeur.to_str(), encoding="utf-8")
    _ecrire(reseau.to("cpu").eval(), entrees([m for m, *_ in morceaux[:2]], carte), sortie)
    # Écrite en dernier : un dossier sans carte est un entraînement interrompu.
    (sortie / CARTE).write_text(carte.model_dump_json(indent=2), encoding="utf-8")
    return carte


_Prepare = tuple[Morceau, int, list[int]]
"""Un morceau, le rang de son type, et l'étiquette de chacun de ses signes."""


def _preparer(exemple: Exemple, decoupeur: Tokenizer, carte: Carte) -> list[_Prepare]:
    prets = []
    for page in exemple.pages:
        signes = [decoupeur.encode(m.texte, add_special_tokens=False).ids for m in page.mots]
        etiquettes = etiqueter(page, exemple)
        for morceau in decouper(page, signes, carte):
            voulues = [_IGNORE] * len(morceau.signes)
            for rang, place in morceau.mots.items():
                voulues[place] = carte.etiquettes.index(etiquettes[rang])
            prets.append((morceau, carte.types.index(exemple.type), voulues))
    return prets


def _erreur(reseau: Reseau, lot: Sequence[_Prepare], carte: Carte, machine: str) -> Tensor:
    donnees = [
        torch.from_numpy(v).to(machine) for v in entrees([m for m, *_ in lot], carte).values()
    ]
    largeur = donnees[0].shape[1]
    types = torch.tensor([t for _, t, _ in lot], device=machine)
    mots = torch.tensor([v + [_IGNORE] * (largeur - len(v)) for *_, v in lot], device=machine)
    notes_types, notes_mots = reseau(*donnees)
    compter = nn.functional.cross_entropy
    erreur: Tensor = compter(notes_types, types)
    if (mots != _IGNORE).any():
        erreur = erreur + compter(notes_mots.flatten(0, 1), mots.flatten(), ignore_index=_IGNORE)
    return erreur


def _ecrire(reseau: Reseau, exemple: Mapping[str, Any], sortie: Path) -> None:
    lot, longueur = torch.export.Dim("lot"), torch.export.Dim("longueur")
    torch.onnx.export(
        reseau,
        tuple(torch.from_numpy(v) for v in exemple.values()),
        sortie / MODELE,
        input_names=list(exemple),
        output_names=["types", "mots"],
        dynamic_shapes=({0: lot, 1: longueur},) * 3,
        # Un seul fichier : une partie oubliée pendant la copie serait difficile à voir.
        external_data=False,
        dynamo=True,
    )
