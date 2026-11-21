"""Playwright check of the page: grid, search, hover preview, full-screen viewer and arrow keys.

uv run --with playwright --with pytest pytest gallery -q
"""

import sys
from pathlib import Path

import pytest
from PIL import Image

playwright = pytest.importorskip("playwright.sync_api")
sys.path.insert(0, str(Path(__file__).parent))
from build import Artwork, entry, render  # noqa: E402


@pytest.fixture
def page_url(tmp_path):
    artworks = [
        Artwork("aic:1", "aic", "Water Lilies", "Monet", "1906", "images/aic/1.jpg"),
        Artwork("aic:2", "aic", "Haystacks", "Monet", "1890", "images/aic/2.jpg"),
        Artwork("met:3", "met", "Wheat Field", "Van Gogh", "1889", None),
    ]
    for artwork in artworks[:2]:
        path = tmp_path / artwork.image_path
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (400, 300), "blue").save(path)
    page = tmp_path / "gallery" / "index.html"
    page.parent.mkdir(parents=True, exist_ok=True)
    page.write_text(render([entry(a, tmp_path) for a in artworks]))
    return page.as_uri()


def test_browse_preview_and_scan_view(page_url):
    with playwright.sync_playwright() as p:
        browser = p.chromium.launch(channel="chrome")
        page = browser.new_page(viewport={"width": 1280, "height": 800})
        page.goto(page_url)

        cards = page.locator(".card")
        playwright.expect(cards).to_have_count(3)
        playwright.expect(page.locator("#count")).to_have_text("3 of 3")
        playwright.expect(page.locator(".card[data-id='met:3'] .none")).to_have_text("No image")

        cards.first.hover()
        playwright.expect(page.locator("#preview")).to_be_visible()
        playwright.expect(page.locator("#preview p")).to_have_text("Water Lilies · Monet · 1906")

        cards.first.click()
        viewer = page.locator("#viewer")
        playwright.expect(viewer).to_have_class("open")
        playwright.expect(viewer.locator(".cap")).to_contain_text("1 / 3 — aic:1")
        page.keyboard.press("ArrowRight")
        playwright.expect(viewer.locator(".cap")).to_contain_text("2 / 3 — aic:2")
        page.keyboard.press("ArrowLeft")
        playwright.expect(viewer.locator(".cap")).to_contain_text("1 / 3 — aic:1")
        page.keyboard.press("Escape")
        playwright.expect(viewer).not_to_have_class("open")

        page.fill("#q", "haystack")
        playwright.expect(cards).to_have_count(1)
        page.fill("#q", "")
        page.select_option("#src", "met")
        playwright.expect(cards).to_have_count(1)
        browser.close()
