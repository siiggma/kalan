"""Les six erreurs que Kalan peut signaler."""

from enum import StrEnum


class CodeErreur(StrEnum):
    FICHIER_PROTEGE = "FICHIER_PROTEGE"
    FICHIER_ENDOMMAGE = "FICHIER_ENDOMMAGE"
    FORMAT_REFUSE = "FORMAT_REFUSE"
    FICHIER_TROP_GRAND = "FICHIER_TROP_GRAND"
    PAGE_ILLISIBLE = "PAGE_ILLISIBLE"
    MODELE_INDISPONIBLE = "MODELE_INDISPONIBLE"


class ErreurKalan(Exception):
    """Erreur qui arrête la lecture du fichier entier."""

    def __init__(self, code: CodeErreur, message: str) -> None:
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
