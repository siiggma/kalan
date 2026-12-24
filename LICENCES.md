# Licences

Relevé du 24 décembre 2026, d'après les fiches des paquets sur PyPI et les fichiers livrés avec eux. Ce relevé ne remplace pas un avis juridique avant la vente.

## Modèles

| Modèle | Rôle | Licence | Source |
| --- | --- | --- | --- |
| PP-OCRv6 small, détection et lecture | Texte imprimé | Apache 2.0 | Livré dans `rapidocr` 3.10.1 |
| ch_ppocr_mobile_v2.0_cls | Sens des lignes | Apache 2.0 | Livré dans `rapidocr` 3.10.1 |

La déclaration de licence des modèles est dans le fichier `MODEL_LICENSES.md` du paquet `rapidocr`.

## Bibliothèques directes

| Bibliothèque | Version | Licence |
| --- | --- | --- |
| mini-racer | 0.14.1 | ISC ; V8 sous BSD 3 clauses, données ICU sous licence Unicode |
| numpy | 2.5.5 | BSD 3 clauses, 0BSD, MIT, Zlib, CC0 |
| onnxruntime | 1.32.0 | MIT |
| opencv-python-headless | 5.1.0.95 | Apache 2.0 |
| openvino | 2026.5.1 | Apache 2.0 |
| pillow | 13.0.0 | MIT-CMU |
| psutil | 7.2.2 | BSD 3 clauses |
| pydantic | 2.14.4 | MIT |
| pypdfium2 | 5.16.0 | BSD 3 clauses et Apache 2.0, plus les licences de PDFium |
| rapidocr | 3.10.1 | Apache 2.0 |
| regex | 2026.9.29 | Apache 2.0 et CNRI-Python |

## Bibliothèques indirectes à signaler

- `certifi` et `tqdm` contiennent du code sous MPL 2.0. La vente est permise ; une modification de leurs fichiers devrait être publiée.
- `openvino-telemetry` (Apache 2.0) est installé avec OpenVINO. Kalan l'empêche de se charger, car il envoie des statistiques sur Internet.

## Programme externe

LibreOffice (MPL 2.0) est lancé comme programme séparé. Il n'est pas inclus dans ce dépôt.

## Écarté

PyMuPDF : sa licence AGPL ne convient pas à un produit vendu fermé, sauf achat d'une licence commerciale.
