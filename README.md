# Kalan

Moteur de lecture de Colibri Document. Il lit un PDF, une image, un fichier Word ou Excel et donne le texte, la position des mots et les scores. Il fonctionne sur CPU et sans Internet.

## Installer

Il faut Python 3.12 ou plus récent, [uv](https://docs.astral.sh/uv/) et, pour Word et Excel, LibreOffice.

```text
uv sync
```

## Utiliser

```text
uv run kalan lire fichier.pdf
uv run kalan lire fichier.pdf --json
uv run kalan mesurer dossier/
```

```python
from kalan import Kalan

document = Kalan().lire("fichier.pdf")
print(document.texte())
```

Le profil est choisi d'après la machine. On peut l'imposer avec `--profil cpu_8go`, `cpu_16go` ou `gpu`. Le profil `gpu` demande `onnxruntime-gpu` ; il n'a pas encore été essayé.

Si LibreOffice n'est pas trouvé, indiquer son chemin dans la variable `KALAN_SOFFICE`.

## Vérifier le code

```text
uv run ruff check .
uv run ruff format --check .
uv run mypy
uv run pytest
```

## Limites connues

- Le manuscrit n'est ni reconnu, ni signalé : `manuscrit` reste vide.
- Le seuil de flou est une valeur de départ, à régler avec de vrais scans.
- Un ancien fichier `.doc` ou `.xls` protégé est signalé comme endommagé.
