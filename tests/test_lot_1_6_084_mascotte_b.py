"""
Tests - Lot 1.6.084, OPTION B (separable) : mascotte HYBRIDE nettoyee.

Ce fichier n'existe que si l'option B est retenue : PNG remplace + cache-buster ?v=2 sur les <img> servis.
"""
from pathlib import Path

import pytest

_REPO = Path(__file__).resolve().parent.parent


@pytest.mark.parametrize("rel", ["ui/accueil.html", "ui/templates/em/accueil.html"])
def test_option_b_mascot_png_cache_buster(rel):
    src = (_REPO / rel).read_text(encoding="utf-8")
    assert src.count('<img src="/static/hybride-chatbot-lotoia.png?v=2"') == 1, rel
    assert '<img src="/static/hybride-chatbot-lotoia.png"' not in src, rel


def test_option_b_mascot_png_is_png():
    data = (_REPO / "ui/static/hybride-chatbot-lotoia.png").read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
