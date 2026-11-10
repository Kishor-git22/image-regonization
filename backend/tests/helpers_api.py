"""Fixtures and sample data for the API tests."""

import io

from PIL import Image

TEST_API_KEY = "t" * 32

ARTWORK_ROW = {
    "id": "met:1",
    "title": "Wheat Field with Cypresses",
    "date_display": "1889",
    "medium": "Oil on canvas",
    "dimensions": "73.2 x 93.4 cm",
    "classification": "Paintings",
    "description": None,
    "description_licence": None,
    "credit_line": "Purchase, 1993",
    "source": "met",
    "source_url": "https://www.metmuseum.org/art/collection/search/1",
    "licence": "CC0",
    "image_path": "images/met/1.jpg",
    "artist_name": "Vincent van Gogh",
    "birth_year": 1853,
    "death_year": 1890,
    "nationality": "Dutch",
    "bio": "Dutch, 1853-1890",
}



def make_image(fmt: str = "JPEG", size: tuple[int, int] = (256, 256)) -> bytes:
    buffer = io.BytesIO()
    Image.new("RGB", size, "teal").save(buffer, fmt)
    return buffer.getvalue()
