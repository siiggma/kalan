# Kalan

Moteur de lecture de Colibri Document. Il lit un PDF, une image, un fichier Word ou Excel et donne le texte, la position des mots et les scores. Il fonctionne sur CPU et sans Internet.

## Installer

Il faut Python 3.12 ou plus récent, [uv](https://docs.astral.sh/uv/) et, pour Word et Excel, LibreOffice.

```text
uv sync --extra service
```

## Utiliser

```text
uv run kalan lire fichier.pdf
uv run kalan lire fichier.pdf --json
uv run kalan mesurer dossier/
uv run kalan analyser fichier.pdf --types types.json
uv run kalan evaluer jeu_test/ --types types.json
uv run kalan evaluer jeu_test/ --types types.json --gliner modeles/gliner
uv run kalan evaluer jeu_test/ --types types.json --connexion connexion.json
```

```python
from kalan import Kalan

document = Kalan().lire("fichier.pdf")
print(document.texte())
```

`lire(fichier, voir)` donne aussi l'image JPEG de chaque page à la fonction `voir(numero, image)`. L'image est redressée : la position des mots s'y applique directement.

## Reconnaître et extraire

`types.json` décrit les documents attendus : titres, libellés des champs et contrôles.

```json
[{
  "code": "facture", "nom": "Facture", "titres": ["Facture", "Invoice"],
  "champs": [
    {"cle": "numero", "nom": "Numéro", "genre": "numero", "libelles": ["Facture n°"], "obligatoire": true},
    {"cle": "ttc", "nom": "Total TTC", "genre": "montant", "libelles": ["Total TTC"]}
  ],
  "controles": [{"regle": "script", "nom": "Montant", "code": "const valider = ({ champs }) => ({ ok: montant.comparer(champs.ttc, '0') > 0 })"}]
}]
```

Un champ non trouvé reste vide, avec une raison. Dans le jeu de test, `facture.pdf.json` contient la
bonne réponse de `facture.pdf` : `{"type": "facture", "champs": {"numero": "F-1"}}`. Le résultat
compte aussi les erreurs que rien n'a signalées.

Un script JavaScript tourne dans un processus à part, sans fichier ni réseau, pendant une seconde et
avec 64 Mo au plus. `montant.plus`, `moins`, `fois` et `comparer` calculent sans arrondi.

## Champs écrits à la main

Mettre `"manuscrit": true` sur le champ. Kalan trouve le libellé imprimé, serre la zone autour de
l'écriture, puis la donne à un modèle :

```python
from kalan.manuscrit.glm import GlmOcr

with GlmOcr(programme, modele, vision) as glm:
    document = moteur.lire_manuscrit(document, type_attendu, image_de_la_page, glm)
```

`programme` est le `llama-server` de llama.cpp. `modele` et `vision` sont les deux fichiers GGUF de
GLM-OCR. Le modèle tourne sur ce poste, dans un processus à part, et rend sa mémoire à la fin. Une
personne vérifie toujours un document qui contient un champ manuscrit.

Le profil est choisi d'après la machine. On peut l'imposer avec `--profil cpu_8go`, `cpu_16go`, `gpu` ou `sur` (ONNX Runtime, une page à la fois). Le profil `gpu` demande `onnxruntime-gpu` ; il n'a pas encore été essayé.

Si LibreOffice n'est pas trouvé, indiquer son chemin dans la variable `KALAN_SOFFICE`.

## Lire les lignes d'un tableau

`document.tableaux` donne les lignes et les colonnes, avec la place de chaque cellule. Une colonne
reconnue a un rôle : `designation`, `reference`, `quantite`, `unite`, `prix_unitaire`, `taux_tva`,
`remise` ou `montant`. Le tableau est trouvé par la position des mots sous son en-tête. Sans titres de
colonnes, aucun tableau n'est rendu. Ce champ est nouveau ; la version du format reste 1.

Mesuré sur 408 factures fictives, 1 865 lignes : 84 % des lignes ont leur désignation, leur quantité,
leur prix et leur montant justes. Les autres viennent presque toutes d'un texte mal lu.

## Kalan Engine, le service

| Installation | Contenu |
| --- | --- |
| `kalan` | Contrat, client et contrôles : aucun modèle |
| `kalan[moteur]` | La lecture et les modèles, pour un usage direct en Python |
| `kalan[service]` | Le moteur et l'API |

```text
uv run kalan cle creer colibri --dossier donnees --fichier connexion.json
uv run kalan servir --dossier donnees --gliner modeles/gliner
```

```python
from kalan.client import KalanEngine

with KalanEngine.local() as kalan:
    resultat = kalan.lire("facture.pdf", types)
```

Le client cherche sa connexion dans `KALAN_CONNEXION`, sinon dans `/etc/kalan/connexion.json` ou
`C:\ProgramData\Kalan\connexion.json`.

- Le service écoute seulement sa machine. Une écoute sur le réseau demande `--certificat` et
  `--cle-privee`.
- Chaque lecteur est un processus à part. Un fichier piégé n'arrête que lui.
- Fichiers, résultats, profils et corrections sont chiffrés avec `donnees/cle.bin`. Sous Windows, ce
  sont les droits du dossier qui protègent cette clé.
- `effacer` retire tout ce que Kalan garde d'un document. Sinon, il s'efface après 24 heures.
- `--reseau-prive` accepte une écoute sans HTTPS, seulement entre deux conteneurs d'une même machine.
- `--nuextract LLAMA_SERVER MODELE` ajoute un second lecteur, NuExtract 3. Une demande le veut avec
  `second_lecteur` : `si_doute` ou `toujours`. Sa réponse compte seulement si elle est retrouvée dans
  les mots lus. D'accord avec le premier lecteur, elle lève le doute ; seule, elle est à confirmer.
  Il prend 6 Go de mémoire et beaucoup de temps : le garder pour les documents douteux.
- L'API est décrite dans `docs/openapi.json`. Un test refuse tout changement qui n'y est pas.

## Adapter Kalan à la machine

```text
uv run kalan machine
uv run kalan calibrer --sortie donnees/calibrage.json
```

Le calibrage lit des pages fictives avec chaque moteur de calcul installé, et garde le plus rapide
parmi ceux qui lisent le même texte. Il n'est plus suivi si le processeur, les cœurs, la mémoire ou
une version change. Rien n'a encore été mesuré sur un processeur AMD.

Mesuré sur 4 cœurs Intel à 2,3 GHz, 20 factures fictives d'une page, avec GLiNER : 17 pages par minute
et 3,2 Go avec un lecteur, 21 pages et 6 Go avec deux. Avec toute l'application Colibri Document, sur
250 pages fictives (150 images, 100 pages avec texte) : 36 pages par minute et 3,1 Go avec un lecteur,
42 pages et 5,3 Go avec deux, base et écrans compris.

## Réutiliser une correction

`kalan.extraction.memoire.completer(document, type_attendu, exemples)` reprend la place d'une valeur
corrigée par une personne, dans un document de même présentation. Rien n'est entraîné. Une seule
correction donne une valeur « à confirmer » ; deux corrections d'accord suffisent pour l'accepter.

Le module `kalan.placement` va plus loin : avec un à trois documents où une personne a montré les
valeurs, il retrouve la place de chaque champ même si un tableau s'allonge ou si un repère est mal
lu. Il réunit dix techniques : repères de Levenshtein, distances bayésiennes, notes de Student,
graphe de la page, affectation hongroise, alignement de Needleman-Wunsch, chaîne de Markov, plus
proches voisins (TF-IDF), propagation de croyance, empilement calibré. L'empilement livré (`pile.json`) est
appris sur des factures générées, avec `kalan.placement.entrainement` ; il n'a jamais été mesuré sur
de vraies factures.

## Aider la recherche d'un champ

En plus de ses libellés, un champ peut avoir :

- `reperes` : des textes imprimés, avec la place de la valeur (`droite`, `dessous`, `gauche`,
  `dessus`), une distance et une tolérance en millimètres. Dans la tolérance, la note vaut 1 ; elle
  tombe à 0 au double. Deux repères, l'un au-dessus et l'autre en dessous, encadrent la valeur.
  `presence` vaut `obligatoire`, `facultatif` ou `interdit` : une page interdite est ignorée ;
- `recherches` : `libelle`, `motif` (expression régulière), `signes`, `date`, `montant`, `telephone`,
  `paragraphe`, `code_barres`, `groupe`, `case` et `signature`, essayées dans l'ordre tant qu'aucune
  réponse n'est sûre. Un `groupe` avec un `minimum` accepte des éléments absents ;
- `exclusions` : les parties de la page où ne pas chercher. Avec une `ancre`, une partie suit un texte
  imprimé ; si ce texte manque, elle ne sert pas ;
- `page` : `toutes`, `premiere`, `derniere` ou `plage`, avec `page_debut` et `page_fin` ;
- `script` : du JavaScript isolé. `preparer` restreint l'endroit où chercher, `noter` écarte ou baisse
  une réponse. Il ne peut ni créer une valeur, ni augmenter un score ;
- `choix` : quelle réponse garder s'il y en a plusieurs. Sans choix, une personne décide ;
- `ancre` : le repère que suit la `zone`, au lieu d'une place fixe dans la page ;
- `exactitude` : `exacte`, `normale` ou `large`, pour un libellé ou un repère mal lu.

`kalan.extraction.regles.repondre` donne toutes les réponses de chaque recherche.
`kalan.extraction.voisins.proposer_reperes` propose les repères d'une valeur montrée.

Une case à cocher (`case`) remplit un champ « liste » ou « oui ou non ». Une `signature` répond « oui »
ou « non » dans une zone ou près d'un repère ; un tampon ou un logo compte aussi. Ces deux réponses
viennent de l'image et passent toujours par une personne. Sans image (`Page.dessins_lus` faux), le
champ reste vide. Essayé seulement sur des formulaires dessinés ; un bouton rond n'est pas reconnu.

Un texte couché dans une page droite est lu dans les deux sens. `Mot.vertical` dit s'il monte ou
descend, et ses mots forment une ligne à part.

`kalan.extraction.appris.chercher` propose les libellés que des corrections montrent, s'ils aident au
moins deux documents et n'en abîment aucun. L'application les fait accepter par une personne.

Un repère peut aussi être un trait, un espace blanc, un code-barres ou un autre champ.

`kalan.extraction.auto` trouve ces réglages seul, à partir de documents où les valeurs sont montrées :
chaque document est lu avec un réglage appris sur les autres, et le meilleur est gardé.

## Régler des tableaux et des variantes

`TypeAttendu.tableaux` décrit les colonnes à lire, sous une ligne de titres ou par des éléments qui se
répètent. Un tableau continue sur la page suivante, même sans titres répétés. `maitresse` est la colonne
qui ouvre chaque ligne, et `exceptions` les mots qui n'en ouvrent pas. `TypeAttendu.interdits` écarte
un type si un de ces textes est en haut de la première page. `TypeAttendu.variantes` remplace des champs quand les textes d'un fournisseur sont imprimés.
Si deux variantes correspondent, aucune ne sert. `kalan.classement.propositions.proposer` regroupe
des documents corrigés d'une même présentation ; l'application décide d'en faire une variante.

## Entraîner un modèle

Sur une machine adaptée, jamais sur le serveur du client :

```
uv sync --extra entrainement
uv run kalan entrainer jeu-3 --depart lilt-xlm-roberta-base --sortie modele-3 --nom modele-3
```

`jeu-3` est exporté par Colibri Document. S'il contient `validation.jsonl`, le meilleur passage sur
ces documents est gardé, au lieu du dernier. Le jeu de test ne sert jamais ici. Le modèle est rapproché des règles : quand ils ne sont pas
d'accord, la valeur part en vérification. Un champ que le modèle n'a jamais vu reste aux règles.
Seul un modèle minuscule, sur des données fabriquées, a été entraîné à ce jour. La qualité réelle
n'est donc pas mesurée.

## Vérifier le code

```text
uv sync --extra service
uv run --extra service ruff check .
uv run --extra service ruff format --check .
uv run --extra service mypy
uv run --extra service pytest
```

## Une seule chaîne d'extraction

`kalan/chaine.py` enchaîne le type, les règles, la mémoire, le calcul, les clés de contrôle (IBAN et
SIRET), GLiNER s'il est fourni, puis les contrôles. L'application et `kalan evaluer` passent par là.

`tests/reference/resultats.json` garde les résultats sur un corpus fictif. Après un changement voulu,
le refaire avec `PYTHONPATH=tests uv run python tests/corpus.py` et relire la différence.

## Limites connues

- GLM-OCR, mesuré sur 4 cœurs sans GPU et des images publiques : 33 numéros de 6 chiffres exacts sur
  40, en 1 seconde chacun, et 17 % de signes faux sur 40 lignes de français. Trois numéros faux
  avaient un score supérieur à 0,9 : une personne doit toujours vérifier. Aucun vrai document essayé.
- Le manuscrit n'est cherché que dans les champs déclarés manuscrits, pas dans toute la page.
- Une clé juste prouve qu'un IBAN ou un SIRET est bien lu, pas qu'il est celui du fournisseur. Avec
  deux SIRET justes dans le document, une personne confirme.
- Les scores des règles sont choisis à la main. Ils ne disent pas encore une probabilité.
- Le seuil de flou est une valeur de départ, à régler avec de vrais scans.
- Un ancien fichier `.doc` ou `.xls` protégé est signalé comme endommagé.
