"""ArtLens-1 training (#238). The data parts run anywhere; a tiny training run needs the train extra."""

import sys

import cv2
import numpy as np
import pytest
from artlens_ai import embedding, train
from artlens_ai.settings import Settings
from helpers_ai import artwork


def test_held_out_artworks_take_their_duplicate_records_with_them():
    groups = {"met:1": "g1", "aic:9": "g1", "met:2": "g2", "aic:8": "g2"}
    assert train.held_out(["met:1", "met:3"], groups) == {"met:1", "aic:9", "met:3"}


def test_the_held_out_artworks_are_the_eval_seeds_own(monkeypatch):
    seen = []

    def queries(settings, count, seed):
        seen.append((count, seed))
        return [("met:1", "angled", b""), ("met:2", "zoomed", b"")]

    monkeypatch.setattr(train.evaluation, "synthetic_queries", queries)
    assert train.eval_artworks(None, 41, 200) == ["met:1", "met:2"]
    assert seen == [(200, 41)]


def test_the_catalogue_is_every_indexed_artwork_with_an_image(monkeypatch, tmp_path):
    class Connection:
        def execute(self, sql):
            return self

        def fetchall(self):
            return [("met:1", "images/1.jpg"), ("met:2", "images/2.jpg")]

        def __enter__(self):
            return self

        def __exit__(self, *_):
            return False

    monkeypatch.setattr(train, "connect", lambda settings: Connection())
    monkeypatch.setattr(train.index, "qdrant", lambda settings: None)
    monkeypatch.setattr(train.index, "indexed_ids", lambda client: {"met:2"})
    assert train.catalogue(Settings(data_dir=tmp_path)) == [("met:2", tmp_path / "images/2.jpg")]


def test_a_training_pair_is_the_artwork_and_a_repeatable_phone_view(tmp_path):
    path = tmp_path / "a.jpg"
    cv2.imwrite(str(path), artwork(1, (600, 500)))
    anchor, view = train.pair(path, 0, 3)
    assert anchor.shape == view.shape == (3, embedding.SIDE, embedding.SIDE)
    assert np.array_equal(view, train.pair(path, 0, 3)[1])
    assert not np.array_equal(view, train.pair(path, 1, 3)[1])


def test_an_unreadable_image_trains_as_blank_and_is_reported(tmp_path, caplog):
    path = tmp_path / "broken.jpg"
    path.write_bytes(b"not an image")
    assert train._read(path).shape == (embedding.SIDE, embedding.SIDE, 3)
    assert "could not read" in caplog.text


@pytest.fixture
def tiny_model():
    pytest.importorskip("torch")
    transformers = pytest.importorskip("transformers")
    config = transformers.Dinov2Config(
        hidden_size=32, num_hidden_layers=12, num_attention_heads=2, intermediate_size=64, image_size=224
    )
    return transformers.Dinov2Model(config)


def test_only_the_last_four_layers_and_the_final_norm_train(tiny_model):
    trained = train.freeze_early_layers(tiny_model)
    names = {name for name, parameter in tiny_model.named_parameters() if parameter.requires_grad}
    assert trained == sum(p.numel() for p in tiny_model.parameters() if p.requires_grad)
    assert any(name.startswith("encoder.layer.11.") for name in names)
    assert not any(name.startswith(("encoder.layer.7.", "embeddings.")) for name in names)
    assert any(name.startswith("layernorm") for name in names)


def test_a_tiny_run_changes_only_the_trained_layers_and_exports_a_usable_model(tiny_model, tmp_path, monkeypatch):
    import torch

    items = []
    for seed in range(4):
        path = tmp_path / f"{seed}.jpg"
        cv2.imwrite(str(path), artwork(seed, (300, 260)))
        items.append((f"met:{seed}", path))
    before = {name: value.clone() for name, value in tiny_model.state_dict().items()}
    model = train.train(tiny_model, items, epochs=1, batch=2)
    after = model.state_dict()

    def changed(prefix: str) -> bool:
        return any(not torch.equal(before[name], after[name]) for name in before if name.startswith(prefix))

    assert not changed("encoder.layer.0.")
    assert not changed("embeddings.")
    assert changed("encoder.layer.11.")

    settings = Settings(data_dir=tmp_path)
    onnx_path = embedding.model_path(settings)
    monkeypatch.setattr(embedding, "MODEL_SHA256", train.export(model, onnx_path))
    embedding._load.cache_clear()
    try:
        image = artwork(1, (300, 260))
        vector = embedding.embed(settings, image)
        with torch.no_grad():
            expected = model(pixel_values=torch.from_numpy(embedding.prepare(image)[None])).last_hidden_state[0, 0]
        assert vector.shape == (32,)
        assert np.allclose(vector, (expected / expected.norm()).numpy(), atol=1e-4)
    finally:
        embedding._load.cache_clear()


def test_export_needs_somewhere_to_write(monkeypatch, tmp_path):
    pytest.importorskip("torch")
    monkeypatch.setattr(sys, "argv", ["train", "--export", str(tmp_path / "w.pt")])
    with pytest.raises(SystemExit):
        train.main()
