"""ArtLens-1 training (#238). The data parts run anywhere; a tiny training run needs the train extra."""

import os
import sys
from pathlib import Path

import cv2
import numpy as np
import pytest
from artlens_ai import embedding, train
from artlens_ai.settings import Settings
from helpers_ai import artwork

REAL_ALLOWED_ROOTS = train.ALLOWED_ROOTS


@pytest.fixture(autouse=True)
def _allow_tmp(monkeypatch, tmp_path):
    monkeypatch.setattr(train, "ALLOWED_ROOTS", (os.path.realpath(tmp_path / "root"), os.path.realpath(tmp_path)))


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


@pytest.fixture
def tiny_dinov3():
    pytest.importorskip("torch")
    transformers = pytest.importorskip("transformers")
    config = transformers.DINOv3ViTConfig(
        hidden_size=32,
        num_hidden_layers=12,
        num_attention_heads=2,
        intermediate_size=64,
        image_size=224,
        patch_size=16,
        num_register_tokens=4,
    )
    return transformers.DINOv3ViTModel(config)


def _images(tmp_path, count=4):
    items = []
    for seed in range(count):
        path = tmp_path / f"{seed}.jpg"
        cv2.imwrite(str(path), artwork(seed, (300, 260)))
        items.append((f"met:{seed}", path))
    return items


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


def test_the_number_of_trained_layers_can_change_and_is_checked(tiny_model):
    train.freeze_early_layers(tiny_model, layers=2)
    names = {name for name, parameter in tiny_model.named_parameters() if parameter.requires_grad}
    assert any(name.startswith("encoder.layer.10.") for name in names)
    assert not any(name.startswith("encoder.layer.9.") for name in names)
    with pytest.raises(ValueError):
        train.freeze_early_layers(tiny_model, layers=13)
    with pytest.raises(ValueError):
        train.freeze_early_layers(tiny_model, layers=0)


def test_dinov3_trains_its_last_blocks_and_final_norm(tiny_dinov3):
    train.freeze_early_layers(tiny_dinov3)
    names = {name for name, parameter in tiny_dinov3.named_parameters() if parameter.requires_grad}
    assert any(name.startswith("model.layer.11.") for name in names)
    assert any(name.startswith("model.layer.8.") for name in names)
    assert not any(name.startswith(("model.layer.7.", "embeddings.")) for name in names)
    assert any(name.startswith("norm.") for name in names)


def test_a_tiny_dinov3_run_exports_a_usable_model(tiny_dinov3, tmp_path, monkeypatch):
    import torch

    model = train.train(tiny_dinov3, _images(tmp_path), epochs=1, batch=2)
    settings = Settings(data_dir=tmp_path)
    onnx_path = embedding.model_path(settings)
    monkeypatch.setattr(embedding, "MODEL_SHA256", train.export(model, onnx_path))
    embedding._load.cache_clear()
    try:
        image = artwork(1, (300, 260))
        vector = embedding.embed(settings, image)
        with torch.no_grad():
            expected = model(pixel_values=torch.from_numpy(embedding.prepare(image)[None])).last_hidden_state[0, 0]
        # DINOv3's rotary embeddings drift by ~1e-4 per value through ONNX; the direction is what search uses.
        assert float(vector @ (expected / expected.norm()).numpy()) > 0.9999
    finally:
        embedding._load.cache_clear()


def test_a_base_without_a_pinned_revision_needs_one(monkeypatch):
    transformers = pytest.importorskip("transformers")
    calls = []
    monkeypatch.setattr(
        transformers.AutoModel, "from_pretrained", lambda name, revision: calls.append((name, revision))
    )
    with pytest.raises(ValueError, match="--base-revision"):
        train.load_base("dinov3-vits16")
    train.load_base("dinov3-vits16", "abc123")
    train.load_base()
    assert calls == [
        ("facebook/dinov3-vits16-pretrain-lvd1689m", "abc123"),
        (train.BASE, train.BASE_REVISION),
    ]


def test_the_default_options_train_exactly_as_before(tiny_model, tmp_path):
    import copy

    import torch

    items = _images(tmp_path)
    twin = copy.deepcopy(tiny_model)
    plain = train.train(tiny_model, items, epochs=1, batch=2).state_dict()
    spelled_out = train.train(
        twin, items, epochs=1, batch=2, layers=4, views=1, hard_negatives=False, tcm_weight=0.0, amp=False
    ).state_dict()
    assert all(torch.equal(plain[name], spelled_out[name]) for name in plain)


def test_more_views_and_hard_negatives_and_tcm_still_train(tiny_model, tmp_path):
    import torch

    before = {name: value.clone() for name, value in tiny_model.state_dict().items()}
    model = train.train(
        tiny_model, _images(tmp_path), epochs=1, batch=2, views=2, hard_negatives=True, tcm_weight=0.5, amp=True
    )
    after = model.state_dict()
    assert any(not torch.equal(before[n], after[n]) for n in before if n.startswith("encoder.layer.11."))
    assert all(torch.equal(before[n], after[n]) for n in before if n.startswith("embeddings."))


def test_bad_options_are_refused(tiny_model, tmp_path):
    with pytest.raises(ValueError):
        train.train(tiny_model, _images(tmp_path), epochs=1, batch=2, views=0)
    with pytest.raises(ValueError):
        train.train(tiny_model, _images(tmp_path), epochs=1, batch=2, tcm_weight=-1)


def test_tcm_penalises_only_pairs_on_the_wrong_side_of_its_margins():
    torch = pytest.importorskip("torch")
    good = torch.tensor([[0.9, 0.1], [0.2, 0.8]])
    assert train.tcm_loss(good).item() == 0
    bad = torch.tensor([[0.5, 0.6], [0.1, 0.9]])
    # right pairs: 0.5 is 0.2 short of 0.7, 0.9 is fine -> mean 0.1; wrong pairs: 0.6 is 0.3 over 0.3,
    # 0.1 is fine -> mean 0.15
    assert train.tcm_loss(bad).item() == pytest.approx(0.1 + 0.15)
    assert train.tcm_loss(bad, positive=0.4, negative=0.7).item() == 0


def test_records_of_one_picture_are_not_counted_as_wrong_pairs():
    torch = pytest.importorskip("torch")
    same = train.same_picture(torch.tensor([5, 5, 7]))
    assert same.tolist() == [[False, True, False], [True, False, False], [False, False, False]]
    similarity = torch.tensor([[0.9, 0.95, 0.1], [0.95, 0.9, 0.1], [0.1, 0.1, 0.9]])
    assert train.tcm_loss(similarity, same).item() == 0
    assert train.tcm_loss(similarity).item() > 0


VECTORS = np.array([[1, 0], [0.99, 0.1], [0, 1], [0.1, 0.99], [-1, 0], [-0.99, -0.1]], np.float32)


def test_hard_batches_group_look_alikes_and_use_each_artwork_once():
    import random

    batches = train.hard_batches(VECTORS, 2, random.Random(1))
    assert sorted(sorted(b) for b in batches) == [[0, 1], [2, 3], [4, 5]]
    five = train.hard_batches(VECTORS[:5], 2, random.Random(1))
    assert all(len(b) == 2 for b in five) and len({i for b in five for i in b}) == 4


def test_hard_batches_never_hold_two_records_of_one_picture():
    import random

    keys = [0, 0, 1, 1, 2, 2]  # 0 and 1 are the same picture, and so on: the nearest look-alikes
    for seed in range(20):
        batches = train.hard_batches(VECTORS, 2, random.Random(seed), keys)
        assert batches and all(len({keys[i] for i in b}) == len(b) for b in batches)


def test_hard_batches_fill_leftovers_instead_of_dropping_them():
    import random

    vectors = np.random.default_rng(3).normal(size=(50, 8)).astype(np.float32)
    for seed in range(10):
        used = [i for b in train.hard_batches(vectors, 8, random.Random(seed)) for i in b]
        assert len(used) == len(set(used)) and len(vectors) - len(used) < 8
    keys = [n // 2 for n in range(50)]  # 25 pictures with two records each
    for seed in range(10):
        batches = train.hard_batches(vectors, 8, random.Random(seed), keys)
        used = [i for b in batches for i in b]
        assert len(used) == len(set(used)) and len(used) >= 40
        assert all(len({keys[i] for i in b}) == 8 for b in batches)


def test_duplicate_records_in_one_batch_are_not_pushed_apart(tiny_model, tmp_path, caplog):
    import logging

    items = _images(tmp_path, 2)
    items = [items[0], ("aic:0", items[0][1])]  # two records of one picture, one batch
    # Masked, each row's only candidate is its own pair: InfoNCE is 0, nothing pushes them apart.
    with caplog.at_level(logging.INFO, logger="artlens_ai.train"):
        train.train(tiny_model, items, epochs=1, batch=2, groups={"met:0": "g", "aic:0": "g"})
    assert "InfoNCE 0.000" in caplog.text
    caplog.clear()
    with caplog.at_level(logging.INFO, logger="artlens_ai.train"):
        train.train(tiny_model, items, epochs=1, batch=2)
    assert "InfoNCE 0.000" not in caplog.text


@pytest.mark.parametrize("hard", [False, True])
def test_a_stopped_run_resumes_exactly_where_it_stopped(tiny_model, tmp_path, hard):
    import copy

    import torch

    items = _images(tmp_path, 16)
    twin = copy.deepcopy(tiny_model)
    config = {"base": "dinov2-small"}
    checkpoints = tmp_path / "ckpt"
    options = {"batch": 2, "views": 2, "hard_negatives": hard}
    straight = train.train(tiny_model, items, epochs=2, **options).state_dict()

    train.train(twin, items, epochs=1, checkpoint_dir=checkpoints, config=config, **options)
    saved = torch.load(checkpoints / train.CHECKPOINT, weights_only=True)
    assert saved["epoch"] == 0 and saved["config"] == config and "torch" in saved["versions"]
    assert not (checkpoints / "last.tmp").exists()
    fresh = copy.deepcopy(twin)  # a new session: only the checkpoint carries over
    resumed = train.train(fresh, items, epochs=2, checkpoint_dir=checkpoints, resume=True, config=config, **options)
    assert torch.load(checkpoints / train.CHECKPOINT, weights_only=True)["epoch"] == 1
    assert all(torch.equal(straight[n], resumed.state_dict()[n]) for n in straight)


def test_resume_refuses_other_settings_or_a_missing_checkpoint(tiny_model, tmp_path):
    items = _images(tmp_path)
    with pytest.raises(FileNotFoundError):
        train.train(tiny_model, items, epochs=1, batch=2, checkpoint_dir=tmp_path / "none", resume=True)
    train.train(tiny_model, items, epochs=1, batch=2, checkpoint_dir=tmp_path / "ckpt", config={"layers": 4})
    with pytest.raises(ValueError, match="other settings"):
        train.train(
            tiny_model, items, epochs=2, batch=2, checkpoint_dir=tmp_path / "ckpt", resume=True, config={"layers": 2}
        )


def test_a_manifest_lists_images_inside_its_folder_only(tmp_path):
    (tmp_path / "manifest.csv").write_text("id,path,group\nmet:1,images/met_1.jpg,g\naic:2,images/aic_2.jpg,\n")
    items, groups = train.read_manifest(tmp_path / "manifest.csv")
    assert items == [
        ("met:1", (tmp_path / "images/met_1.jpg").resolve()),
        ("aic:2", (tmp_path / "images/aic_2.jpg").resolve()),
    ]
    assert groups == {"met:1": "g"}
    (tmp_path / "manifest.csv").write_text("id,path,group\nmet:1,../../etc/passwd,\n")
    with pytest.raises(ValueError, match="outside"):
        train.read_manifest(tmp_path / "manifest.csv")
    (tmp_path / "manifest.csv").write_text("artwork,file\nmet:1,a.jpg\n")
    with pytest.raises(ValueError, match="columns"):
        train.read_manifest(tmp_path / "manifest.csv")


def test_resume_needs_a_checkpoint_folder(monkeypatch, tmp_path):
    pytest.importorskip("torch")
    monkeypatch.setattr(sys, "argv", ["train", "--out", str(tmp_path / "w.pt"), "--resume"])
    with pytest.raises(SystemExit):
        train.main()


def _pack(tmp_path, held=("met:9",), seed=41):
    import json

    manifest = tmp_path / "manifest.csv"
    manifest.write_text("id,path,group\nmet:1,images/met_1.jpg,g\n")
    record = {"seed": seed, "held_out": list(held), "manifest_sha256": embedding.sha256(manifest)}
    (tmp_path / train.HOLDOUT_FILE).write_text(json.dumps(record))
    return manifest


def test_training_from_a_manifest_needs_no_databases(monkeypatch, tmp_path):
    pytest.importorskip("torch")
    seen = {}
    monkeypatch.setattr(train, "Settings", lambda: pytest.fail("a manifest run must not read the settings"))
    monkeypatch.setattr(train, "load_base", lambda base, revision: "model")

    def fake_train(model, items, *args, **kwargs):
        seen.update(items=items, groups=kwargs["groups"], config=kwargs["config"])
        return type("M", (), {"state_dict": lambda self: {}})()

    monkeypatch.setattr(train, "train", fake_train)
    manifest = _pack(tmp_path)
    monkeypatch.setattr(
        sys,
        "argv",
        ["train", "--manifest", str(manifest), "--out", str(tmp_path / "w.pt"), "--amp"],
    )
    train.main()
    assert [artwork_id for artwork_id, _ in seen["items"]] == ["met:1"] and seen["groups"] == {"met:1": "g"}
    config = seen["config"]
    assert config["base"] == "dinov2-small" and config["artworks"] == 1 and config["amp"] is True
    assert config["hold_out_seed"] == 41 and config["manifest_sha256"] == embedding.sha256(manifest)


def test_a_pack_is_refused_when_its_hold_out_cannot_be_trusted(tmp_path):
    manifest = _pack(tmp_path)
    items, _ = train.read_manifest(manifest)
    assert train.check_holdout(manifest, items, None)["seed"] == 41
    assert train.check_holdout(manifest, items, 41)["seed"] == 41
    with pytest.raises(ValueError, match="seed 41"):
        train.check_holdout(manifest, items, 29)
    with pytest.raises(ValueError, match="held-out"):
        train.check_holdout(_pack(tmp_path, held=("met:1",)), items, None)
    manifest = _pack(tmp_path)
    manifest.write_text(manifest.read_text() + "met:9,images/met_9.jpg,\n")
    with pytest.raises(ValueError, match="changed"):
        train.check_holdout(manifest, items, None)
    (tmp_path / train.HOLDOUT_FILE).unlink()
    with pytest.raises(ValueError, match="missing"):
        train.check_holdout(manifest, items, None)


def test_a_manifest_with_an_empty_or_repeated_entry_is_refused(tmp_path):
    manifest = tmp_path / "manifest.csv"
    manifest.write_text("id,path,group\nmet:1,,\n")
    with pytest.raises(ValueError, match="empty"):
        train.read_manifest(manifest)
    manifest.write_text("id,path,group\nmet:1,a.jpg,\nmet:1,b.jpg,\n")
    with pytest.raises(ValueError, match="twice"):
        train.read_manifest(manifest)


def test_a_hold_out_record_missing_a_field_is_refused(tmp_path):
    manifest = _pack(tmp_path)
    (tmp_path / train.HOLDOUT_FILE).write_text('{"seed": 41}')
    with pytest.raises(ValueError, match="lacks"):
        train.check_holdout(manifest, [], None)


def test_an_epoch_that_trains_nothing_stops_the_run(tiny_model, tmp_path):
    with pytest.raises(ValueError, match="trained nothing"):
        train.train(tiny_model, _images(tmp_path, 3), epochs=1, batch=4, checkpoint_dir=tmp_path / "ckpt")
    assert not (tmp_path / "ckpt" / train.CHECKPOINT).exists()
    with pytest.raises(ValueError, match="batch"):
        train.train(tiny_model, _images(tmp_path, 3), epochs=1, batch=1)


def test_an_unreadable_pack_image_stops_training(tiny_model, tmp_path):
    items = _images(tmp_path)
    (tmp_path / "broken.jpg").write_bytes(b"not an image")
    items[0] = ("met:0", tmp_path / "broken.jpg")
    with pytest.raises(FileNotFoundError):
        train.train(tiny_model, items, epochs=1, batch=2, strict_images=True)


def test_resuming_with_other_library_versions_warns(tiny_model, tmp_path, monkeypatch, caplog):
    items = _images(tmp_path)
    train.train(tiny_model, items, epochs=1, batch=2, checkpoint_dir=tmp_path / "ckpt")
    monkeypatch.setattr(train, "_versions", lambda: {"torch": "other"})
    train.train(tiny_model, items, epochs=2, batch=2, checkpoint_dir=tmp_path / "ckpt", resume=True)
    assert "other libraries" in caplog.text


@pytest.mark.parametrize("option", ["--batch", "--layers", "--views", "--epochs"])
def test_counts_below_one_are_refused_at_the_command_line(monkeypatch, tmp_path, option):
    pytest.importorskip("torch")
    monkeypatch.setattr(sys, "argv", ["train", "--out", str(tmp_path / "w.pt"), option, "0"])
    with pytest.raises(SystemExit):
        train.main()


def test_main_resumes_from_the_checkpoint_folder_with_the_pack_images_strict(monkeypatch, tmp_path):
    pytest.importorskip("torch")
    seen = {}
    monkeypatch.setattr(train, "load_base", lambda base, revision: "model")

    def fake_train(model, items, *args, **kwargs):
        seen.update(kwargs)
        return type("M", (), {"state_dict": lambda self: {}})()

    monkeypatch.setattr(train, "train", fake_train)
    manifest = _pack(tmp_path)
    argv = ["train", "--manifest", str(manifest), "--out", str(tmp_path / "w.pt")]
    monkeypatch.setattr(sys, "argv", [*argv, "--checkpoint-dir", str(tmp_path / "ckpt"), "--resume"])
    train.main()
    assert seen["resume"] is True and seen["strict_images"] is True
    assert seen["checkpoint_dir"] == (tmp_path / "ckpt").resolve()


def test_the_allowed_folders_are_the_repo_data_and_kaggle():
    repo = Path(train.__file__).resolve().parents[2]
    expected = (os.path.realpath(repo / "data"), os.path.realpath("/kaggle"))
    assert expected == REAL_ALLOWED_ROOTS


def test_paths_must_stay_inside_the_allowed_folders(monkeypatch, tmp_path):
    root = os.path.realpath(tmp_path / "root")
    monkeypatch.setattr(train, "ALLOWED_ROOTS", (root, os.path.realpath(tmp_path / "other")))
    (tmp_path / "root" / "data").mkdir(parents=True)
    assert train.confine(None) is None
    assert train.confine(tmp_path / "root" / "data" / "w.pt") == Path(root) / "data" / "w.pt"
    assert train.confine(tmp_path / "root") == Path(root)
    assert train.confine(tmp_path / "other" / "w.pt") == Path(os.path.realpath(tmp_path / "other")) / "w.pt"
    for outside in [tmp_path / "root" / ".." / "w.pt", tmp_path / "rootless" / "w.pt", Path("/etc/passwd")]:
        with pytest.raises(ValueError, match="outside"):
            train.confine(outside)
    with pytest.raises(ValueError, match="outside"):
        train.confine(Path(root + "x") / "w.pt")
    (tmp_path / "root" / "escape").symlink_to(tmp_path)
    with pytest.raises(ValueError, match="outside"):
        train.confine(tmp_path / "root" / "escape" / "w.pt")


@pytest.mark.parametrize("option", ["--manifest", "--checkpoint-dir", "--out", "--export", "--onnx"])
def test_the_command_refuses_a_file_path_outside_the_allowed_folders(monkeypatch, tmp_path, option):
    pytest.importorskip("torch")
    root = tmp_path / "root"
    root.mkdir()
    monkeypatch.setattr(train, "ALLOWED_ROOTS", (os.path.realpath(root), os.path.realpath(root)))
    argv = ["train", "--out", str(root / "w.pt"), "--export", str(root / "w.pt")]
    argv += ["--onnx", str(root / "m.onnx"), option, str(tmp_path / "elsewhere")]
    monkeypatch.setattr(train, "load_base", lambda *a: pytest.fail("nothing may load"))
    monkeypatch.setattr(sys, "argv", argv)
    with pytest.raises(SystemExit):
        train.main()


def test_reading_a_manifest_outside_the_allowed_folders_is_refused(monkeypatch, tmp_path):
    inside, outside = tmp_path / "in", tmp_path / "inx"
    inside.mkdir()
    outside.mkdir()
    (outside / "manifest.csv").write_text("id,path,group\n")
    monkeypatch.setattr(train, "ALLOWED_ROOTS", (os.path.realpath(inside), os.path.realpath(inside)))
    with pytest.raises(ValueError, match="outside"):
        train.read_manifest(outside / "manifest.csv")
    (inside / "escape").symlink_to(outside)
    with pytest.raises(ValueError, match="outside"):
        train.read_manifest(inside / "escape" / "manifest.csv")


def test_a_file_is_read_only_from_an_allowed_folder(tmp_path, monkeypatch):
    data, beside = tmp_path / "data", tmp_path / "data-private"
    data.mkdir()
    beside.mkdir()
    monkeypatch.setattr(train, "ALLOWED_ROOTS", (os.path.realpath(data), os.path.realpath(data)))
    (data / "ours").write_bytes(b"ours")
    (beside / "secret").write_bytes(b"secret")
    (data / "link").symlink_to(beside / "secret")
    assert train.read_confined(data / "ours") == b"ours"
    for path in (beside / "secret", data / "../data-private/secret", data / "link"):
        with pytest.raises(ValueError, match="outside the allowed folders"):
            train.read_confined(path)


def test_a_file_is_moved_only_into_an_allowed_folder(tmp_path, monkeypatch):
    data, beside = tmp_path / "data", tmp_path / "data-private"
    data.mkdir()
    beside.mkdir()
    monkeypatch.setattr(train, "ALLOWED_ROOTS", (os.path.realpath(data), os.path.realpath(data)))
    (data / "new").write_bytes(b"new")
    (data / "link").symlink_to(beside)
    for target in (beside / "new", data / "../data-private/new", data / "link/new"):
        with pytest.raises(ValueError, match="outside the allowed folders"):
            train.move_confined(data / "new", target)
    assert list(beside.iterdir()) == []
    train.move_confined(data / "new", data / "moved")
    assert (data / "moved").read_bytes() == b"new"
    assert not (data / "new").exists()
