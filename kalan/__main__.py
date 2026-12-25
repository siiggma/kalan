import sys

from kalan.commandes import principal

if __name__ == "__main__":
    # Les lecteurs relisent ce fichier à leur démarrage : ils ne doivent pas lancer la commande.
    sys.exit(principal())
