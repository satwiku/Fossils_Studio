import pytest

from scripts import jsonio


def test_dump_is_canonical(tmp_path):
    p = jsonio.dump({"b": 1, "a": {"d": [2, 1], "c": "é"}}, tmp_path / "x" / "out.json")
    assert p.read_bytes() == (
        b'{\n  "a": {\n    "c": "\xc3\xa9",\n    "d": [\n      2,\n      1\n    ]\n  },\n  "b": 1\n}\n'
    )


def test_dump_is_deterministic_and_round_trips(tmp_path):
    obj = {"z": None, "y": [True, 1.5], "x": {"k": "v"}}
    a = jsonio.dump(obj, tmp_path / "a.json").read_bytes()
    b = jsonio.dump(dict(reversed(list(obj.items()))), tmp_path / "b.json").read_bytes()
    assert a == b
    assert jsonio.load(tmp_path / "a.json") == obj


def test_dump_replaces_and_leaves_no_temp_files(tmp_path):
    target = tmp_path / "card.json"
    jsonio.dump({"v": 1}, target)
    jsonio.dump({"v": 2}, target)
    assert jsonio.load(target) == {"v": 2}
    assert [p.name for p in tmp_path.iterdir()] == ["card.json"]


def test_failed_dump_keeps_the_old_file(tmp_path):
    target = tmp_path / "card.json"
    jsonio.dump({"v": 1}, target)
    with pytest.raises(TypeError):
        jsonio.dump({"v": object()}, target)
    assert jsonio.load(target) == {"v": 1}
    assert [p.name for p in tmp_path.iterdir()] == ["card.json"]
