# Licences

Relevé du 24 décembre 2026, d'après les fiches des paquets sur PyPI et les fichiers livrés avec eux. Ce relevé ne remplace pas un avis juridique avant la vente.

## Modèles

| Modèle | Rôle | Licence | Source |
| --- | --- | --- | --- |
| PP-OCRv6 small, détection et lecture | Texte imprimé | Apache 2.0 | Livré dans `rapidocr` 3.10.1 |
| ch_ppocr_mobile_v2.0_cls | Sens des lignes | Apache 2.0 | Livré dans `rapidocr` 3.10.1 |
| GLiNER2.5 multi-v1 (Fastino), version ONNX en 4 bits | Champs sans libellé | Apache 2.0 | Pas dans ce dépôt ; [fichiers ONNX](https://huggingface.co/florian-h05/gliner2.5-multi-v1-onnx-int4) convertis par un tiers à partir du [modèle d'origine](https://huggingface.co/fastino/gliner2.5-multi-v1), à installer à part |
| GLM-OCR, version compressée | Texte manuscrit | MIT | Pas dans ce dépôt ; [fichiers GGUF](https://huggingface.co/ggml-org/GLM-OCR-GGUF) à installer à part |

La déclaration de licence des modèles est dans le fichier `MODEL_LICENSES.md` du paquet `rapidocr`.

## Bibliothèques directes

| Bibliothèque | Version | Licence |
| --- | --- | --- |
| mini-racer | 0.14.1 | ISC ; V8 sous BSD 3 clauses, données ICU sous licence Unicode |
| cryptography (service) | 51.0.1 | Apache 2.0 ou BSD 3 clauses |
| fastapi (service) | 0.168.4 | MIT |
| uvicorn (service) | 0.58.0 | BSD 3 clauses |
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
| tokenizers | 0.23.3 | Apache 2.0 |
| zxing-cpp | 3.2.2 | Apache 2.0 |

## Entraînement seulement

Ces bibliothèques ne sont pas installées chez le client. Elles servent sur la machine d'entraînement.

| Bibliothèque | Version | Licence |
| --- | --- | --- |
| torch | 2.16.0 | BSD, MIT et Apache 2.0 selon les parties ; les paquets CUDA de NVIDIA ont leur propre licence |
| transformers | 5.27.1 | Apache 2.0 |
| onnx | 1.24.0 | Apache 2.0 |
| onnxscript | 0.7.2 | MIT |
| scikit-learn | 1.10.0 | BSD 3 clauses |

Les poids de départ de LiLT + XLM-RoBERTa ne sont pas choisis. **Leur licence exacte est à vérifier
avant tout entraînement d'un modèle vendu.**

## Bibliothèques indirectes à signaler

- `certifi` et `tqdm` contiennent du code sous MPL 2.0. La vente est permise ; une modification de leurs fichiers devrait être publiée.
- `tokenizers` installe `huggingface_hub` (Apache 2.0), qui sait télécharger des modèles. Kalan ne s'en sert
  pas : ses modèles sont lus sur le disque.
- `openvino-telemetry` (Apache 2.0) est installé avec OpenVINO. Kalan l'empêche de se charger, car il envoie des statistiques sur Internet.

## Programmes externes

Chacun est lancé comme programme séparé. Aucun n'est inclus dans ce dépôt.

- LibreOffice (MPL 2.0) convertit les fichiers bureautiques.
- `llama-server`, de llama.cpp (MIT), fait tourner GLM-OCR.

## Écarté

PyMuPDF : sa licence AGPL ne convient pas à un produit vendu fermé, sauf achat d'une licence commerciale.
