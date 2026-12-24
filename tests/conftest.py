import pytest

from kalan import Kalan


@pytest.fixture(scope="session")
def moteur() -> Kalan:
    """Un seul moteur pour tous les tests : charger les modèles prend du temps."""
    return Kalan(profil="cpu_8go")
