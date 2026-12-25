"""Corpus fictif figé : ce que Kalan lit aujourd'hui ne doit pas changer sans qu'on le voie.

Après un changement voulu : `uv run python tests/corpus.py`, puis relire la différence.
"""

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from kalan.modeles import Document
from kalan.types import TypeAttendu

REFERENCE = Path(__file__).parent / "reference" / "resultats.json"
_PAPIER = ["Papier     60,00", "Encre     40,00"]


def _champ(cle: str, nom: str, genre: str, *libelles: str, **autres: object) -> dict[str, Any]:
    return {"cle": cle, "nom": nom, "genre": genre, "libelles": list(libelles), **autres}


FACTURE = TypeAttendu.model_validate(
    {
        "code": "facture",
        "nom": "Facture",
        "titres": ["Facture", "Invoice"],
        "champs": [
            _champ("numero", "Numéro de facture", "numero", "Facture n°", "N°", obligatoire=True),
            _champ("date", "Date de facture", "date", "Date de facture", "Date"),
            _champ("echeance", "Date d'échéance", "date", "Échéance", "Date d'échéance"),
            _champ("client", "Client", "texte", "Client", "Facturé à"),
            _champ("siret", "SIRET du fournisseur", "numero", "SIRET"),
            _champ("ht", "Total HT", "montant", "Total HT"),
            _champ("tva", "Total TVA", "montant", "Total TVA", "TVA"),
            _champ("ttc", "Total TTC", "montant", "Total TTC", "Net à payer", obligatoire=True),
            _champ("iban", "IBAN", "numero", "IBAN"),
        ],
        "controles": [
            {"regle": "calcul", "plus": ["ht", "tva"], "total": "ttc", "taux": ["20", "18", "10"]}
        ],
    }
)
RELEVE = TypeAttendu.model_validate(
    {
        "code": "releve",
        "nom": "Relevé",
        "titres": ["Relevé de compte"],
        "champs": [
            _champ("compte", "Compte", "numero", "Compte"),
            _champ("solde", "Solde", "montant", "Nouveau solde"),
        ],
    }
)
TYPES = [FACTURE, RELEVE]


@dataclass(frozen=True)
class Cas:
    pages: list[list[str]]
    scan: bool = False
    """Lu par l'OCR, au lieu du texte du PDF."""
    vrai: dict[str, str] = field(default_factory=dict)
    """Bonnes réponses. Un champ non cité est absent du document."""


# L'IBAN et les SIRET sont inventés, avec une clé de contrôle juste.
_IBAN = "FR76 3000 1007 9412 3456 7890 185"
_COMPLET = [
    "GARAGE FICTIF",
    "SIRET : 100 001 000 00015",
    "FACTURE",
    "Facture n° : FA-100001",
    "Date de facture : 24/12/2026",
    "Échéance : 23/01/2027",
    "Client : Awa Essai",
    *_PAPIER,
    "Total HT : 100,00 €",
    "Total TVA : 20,00 €",
    "Total TTC : 120,00 €",
    f"IBAN : {_IBAN}",
]
_VRAI = {
    "numero": "FA-100001",
    "date": "2026-12-24",
    "echeance": "2027-01-23",
    "client": "Awa Essai",
    "siret": "10000100000015",
    "ht": "100.00",
    "tva": "20.00",
    "ttc": "120.00",
    "iban": _IBAN.replace(" ", ""),
}
CAS = {
    "facture-complete": Cas([_COMPLET], vrai=_VRAI),
    "facture-scannee": Cas([_COMPLET], scan=True, vrai=_VRAI),
    "facture-deux-pages": Cas([_COMPLET[:9], _COMPLET[9:]], vrai=_VRAI),
    "libelles-inconnus": Cas(
        [
            [
                "FACTURE",
                "Pièce FA-100002 du 12 janvier 2027",
                *_PAPIER,
                "Base imposable     100,00",
                "Taxe     18,00",
                "Somme due     118,00",
            ]
        ],
        vrai={
            "numero": "FA-100002",
            "date": "2027-01-12",
            "ht": "100.00",
            "tva": "18.00",
            "ttc": "118.00",
        },
    ),
    "francs-cfa": Cas(
        [
            [
                "FACTURE",
                "N° 100003",
                "Date : 02/02/2027",
                "Facturé à : Koffi Test",
                "Total HT : 1 000 000 F CFA",
                "TVA 18 % : 180 000 F CFA",
                "Net à payer : 1 180 000 F CFA",
            ]
        ],
        vrai={
            "numero": "100003",
            "date": "2027-02-02",
            "client": "Koffi Test",
            "ht": "1000000",
            "tva": "180000",
            "ttc": "1180000",
        },
    ),
    "deux-taux": Cas(
        [
            [
                "FACTURE",
                "Facture n° : FA-100004",
                "Total HT : 300,00",
                "TVA 20 % : 40,00",
                "TVA 10 % : 10,00",
                "Total TTC : 350,00",
            ]
        ],
        vrai={"numero": "FA-100004", "ht": "300.00", "tva": "50.00", "ttc": "350.00"},
    ),
    "echeance-seule": Cas(
        [
            [
                "FACTURE",
                "Facture n° : FA-100005",
                "Date limite de paiement : 15/03/2027",
                "Total TTC : 90,00",
            ]
        ],
        vrai={"numero": "FA-100005", "ttc": "90.00"},
    ),
    "iban-coupe": Cas(
        [["FACTURE", "Facture n° : FA-100006", "IBAN : FR76 3000", "Total TTC : 90,00"]],
        vrai={"numero": "FA-100006", "ttc": "90.00"},
    ),
    "calcul-faux": Cas(
        [["FACTURE", "N° 100007", "Total HT : 100,00", "TVA : 20,00", "Total TTC : 125,00"]],
        vrai={"numero": "100007", "ht": "100.00", "tva": "20.00", "ttc": "125.00"},
    ),
    "releve": Cas(
        [["RELEVÉ DE COMPTE", "Compte : 100001", "Nouveau solde : 1 250,00"]],
        vrai={"compte": "100001", "solde": "1250.00"},
    ),
    "inconnu": Cas([["Lettre sans titre connu", "Merci de votre visite"]]),
}


def resume(document: Document) -> dict[str, Any]:
    """Ce que l'application utilise, sans les scores ni les positions."""
    return {
        "type": document.type.valeur if document.type else None,
        "champs": {
            c.cle: [c.valeur, c.modele, c.raison] if c.raison else [c.valeur, c.modele]
            for c in document.champs
        },
        "controles": [c.message for c in document.controles],
    }


def ecrire(resultats: dict[str, Any]) -> None:
    texte = json.dumps(resultats, ensure_ascii=False, indent=2)
    # Un champ par ligne : la différence se relit d'un coup d'œil.
    texte = re.sub(r"\[\s+([^\[\]]*?)\s+\]", lambda x: f"[{re.sub(r'\n\s+', ' ', x[1])}]", texte)
    texte += "\n"
    REFERENCE.write_text(texte, encoding="utf-8", newline="\n")


def lire_tout(dossier: Path) -> dict[str, Document]:
    import fabrique

    from kalan import Kalan

    moteur = Kalan(profil="cpu_8go")
    lus = {}
    for nom, cas in CAS.items():
        pages = [fabrique.scan(p) if cas.scan else p for p in cas.pages]
        lus[nom] = moteur.lire(fabrique.pdf(dossier / f"{nom}.pdf", pages))
    return lus


if __name__ == "__main__":
    import tempfile

    from kalan import chaine

    with tempfile.TemporaryDirectory() as provisoire:
        lus = lire_tout(Path(provisoire))
        ecrire({nom: resume(chaine.analyser(lu, TYPES)) for nom, lu in lus.items()})
