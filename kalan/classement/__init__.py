"""Reconnaissance du type d'un document."""

from collections.abc import Sequence
from typing import Protocol

from kalan.modeles import Page, TypeReconnu
from kalan.types import TypeAttendu


class Classeur(Protocol):
    nom: str

    def classer(self, pages: Sequence[Page], types: Sequence[TypeAttendu]) -> TypeReconnu: ...
