"""The times the test262 runner keeps, and the order it takes from them."""

import json

import pytest

from fastenough.js.test262.run import main
from fastenough.js.test262.times import (
    CHUNK_FILES,
    TIMES_FILE,
    plan_chunks,
    read_times,
    write_times,
)


def test_slowest_first_and_slow_files_alone():
    fast = [f"{i:02}" for i in range(16)]
    times = {"b": 60.0, "c": 6.0, "d": 7.0} | dict.fromkeys(fast, 0.1)
    chunks = plan_chunks([*fast, "b", "c", "d"], times)
    assert chunks[:3] == [["b"], ["d"], ["c", *fast[:3]]]
    assert [path for chunk in chunks for path in chunk] == ["b", "d", "c", *fast]


def test_without_times_the_order_stays():
    paths = [f"{i:03}.js" for i in range(4 * CHUNK_FILES + 1)]
    chunks = plan_chunks(paths, {})
    assert [len(chunk) for chunk in chunks] == [CHUNK_FILES] * 4 + [1]
    assert [path for chunk in chunks for path in chunk] == paths
    assert plan_chunks([], {}) == []


def test_fast_files_are_limited_by_count():
    paths = [f"{i:03}.js" for i in range(8 * CHUNK_FILES)]
    chunks = plan_chunks(paths, dict.fromkeys(paths, 0.0))
    assert [len(chunk) for chunk in chunks] == [CHUNK_FILES] * 8


def test_a_few_files_are_spread_over_the_workers():
    paths = [f"{i:02}.js" for i in range(15)]
    assert plan_chunks(paths, {}, jobs=8) == [[path] for path in paths]
    assert {len(chunk) for chunk in plan_chunks(paths * 6, {}, jobs=8)} == {2}


def test_written_times_join_the_old_ones(tmp_path):
    path = tmp_path / TIMES_FILE
    write_times(path, "python", {"a.js": 1.23456, "b.js": 2})
    write_times(path, "other", {"a.js": 9})
    write_times(path, "python", {"b.js": 3})
    assert read_times(path, "python") == {"a.js": 1.235, "b.js": 3.0}
    assert read_times(path, "other") == {"a.js": 9.0}
    assert read_times(path, "none") == {}
    assert [entry.name for entry in tmp_path.iterdir()] == [TIMES_FILE]


@pytest.mark.parametrize("text", ["", "{", "[]", '{"python": 1}', "\udcff", "[" * 9999])
def test_a_damaged_file_counts_as_none(tmp_path, text):
    path = tmp_path / TIMES_FILE
    path.write_bytes(text.encode("utf-8", "surrogateescape"))
    assert read_times(path, "python") == {}
    write_times(path, "python", {"a.js": 1})
    assert read_times(path, "python") == {"a.js": 1.0}


def test_damaged_entries_are_left_out(tmp_path):
    path = tmp_path / TIMES_FILE
    times = {"a": 1, "b": "2", "c": None, "d": -1, "e": float("nan"), "f": True}
    path.write_text(json.dumps({"python": times}))
    assert read_times(path, "python") == {"a": 1.0}


@pytest.fixture
def checkout(tmp_path):
    (tmp_path / "harness").mkdir()
    for name in ("assert.js", "sta.js"):
        (tmp_path / "harness" / name).write_text("")
    tests = tmp_path / "test" / "language"
    tests.mkdir(parents=True)
    (tests / "fast.js").write_text("/*---\n---*/\n1;\n")
    (tests / "slow.js").write_text("/*---\n---*/\nfor (let i = 0; i < 20000; i++) {}\n")
    return tmp_path


@pytest.mark.parametrize("jobs", ["1", "2"])
def test_a_run_records_and_prints_its_times(checkout, capsys, jobs):
    common = [str(checkout), "-j", jobs, "--expected", str(checkout / "none.txt")]
    assert main([*common, "--slowest", "1"]) == 0
    lines = capsys.readouterr().out.splitlines()
    assert lines[1].startswith("slowest 1 files (")
    assert lines[2].endswith(" s  test/language/slow.js")
    times = read_times(checkout / TIMES_FILE, "python")
    assert set(times) == {"test/language/fast.js", "test/language/slow.js"}
    assert times["test/language/slow.js"] > times["test/language/fast.js"]
    # A run of one file leaves the other's time, and 0 prints no list.
    assert main([*common, "--slowest", "0", "test/language/fast.js"]) == 0
    assert "slowest" not in capsys.readouterr().out
    assert set(read_times(checkout / TIMES_FILE, "python")) == set(times)


def test_an_interrupted_run_keeps_its_times(checkout, monkeypatch):
    from fastenough.js.test262 import run

    def interrupted(args, chunks, times):
        times["test/language/fast.js"] = 1.0
        raise KeyboardInterrupt

    monkeypatch.setattr(run, "_results", interrupted)
    with pytest.raises(KeyboardInterrupt):
        main([str(checkout)])
    assert read_times(checkout / TIMES_FILE, "python") == {"test/language/fast.js": 1.0}


def test_times_that_cannot_be_saved_do_not_fail_the_run(checkout, capsys, monkeypatch):
    from fastenough.js.test262 import run

    def refused(path, engine, times):
        raise PermissionError("read-only")

    monkeypatch.setattr(run, "write_times", refused)
    assert main([str(checkout), "--expected", str(checkout / "none.txt")]) == 0
    assert "the times were not saved: read-only" in capsys.readouterr().err
