"""leak_guard.py run against real throwaway git repositories."""

import importlib.util
import pathlib
import subprocess
import sys

import pytest

SCRIPT = pathlib.Path(__file__).resolve().parents[1] / "leak_guard.py"
spec = importlib.util.spec_from_file_location("leak_guard", SCRIPT)
leak_guard = importlib.util.module_from_spec(spec)
sys.modules["leak_guard"] = leak_guard
spec.loader.exec_module(leak_guard)

TERMS = "# private terms\n\nSecretModel\nproject zephyr\n"


def git(repo, *args):
    return subprocess.run(
        ["git", "-C", str(repo), *args], capture_output=True, text=True, check=True, timeout=60
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    path = tmp_path / "r"
    path.mkdir()
    git(path, "init", "-q", "-b", "main")
    git(path, "config", "user.email", "t@example.invalid")
    git(path, "config", "user.name", "t")
    git(path, "config", "commit.gpgsign", "false")
    (path / "README.md").write_text("hello\n", encoding="utf-8")
    git(path, "add", "-A")
    git(path, "commit", "-qm", "base")
    monkeypatch.chdir(path)
    monkeypatch.setenv("LEAK_DENYLIST", TERMS)
    monkeypatch.delenv("LEAK_GUARD_MAX_MB", raising=False)
    monkeypatch.delenv("PR_TITLE", raising=False)
    monkeypatch.delenv("PR_BODY", raising=False)
    return path


def change(repo, files: dict, remove=()):
    base = git(repo, "rev-parse", "HEAD")
    for name, content in files.items():
        target = repo / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if isinstance(content, bytes):
            target.write_bytes(content)
        else:
            target.write_text(content, encoding="utf-8")
    for name in remove:
        (repo / name).unlink()
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "change")
    return base


def run(base, head="HEAD", *extra):
    return leak_guard.main([base, head, *extra])


def test_clean_change_passes(repo, capsys):
    base = change(repo, {"src/app.py": "print('scam check')\n"})
    assert run(base) == 0
    assert "clean" in capsys.readouterr().out


@pytest.mark.parametrize(
    "name", ["model.safetensors", "w/LoRA.GGUF", "ckpt/m.pt", "x.onnx", "a.bin"]
)
def test_model_files_fail(repo, capsys, name):
    base = change(repo, {name: b"\x00\x01"})
    assert run(base) == 1
    assert "model file" in capsys.readouterr().out


def test_term_in_added_line_fails_case_insensitively_without_printing_it(repo, capsys):
    base = change(repo, {"docs/notes.md": "line one\nwe used secretmodel today\n"})
    assert run(base) == 1
    out = capsys.readouterr().out
    assert "file=docs/notes.md,line=2" in out
    assert "secretmodel" not in out.lower()


def test_multi_word_term(repo):
    base = change(repo, {"a.txt": "Results from Project Zephyr\n"})
    assert run(base) == 1


def test_term_in_file_path_fails(repo, capsys):
    base = change(repo, {"bench/secretmodel-results.json": "{}\n"})
    assert run(base) == 1
    assert "file path contains a private term" in capsys.readouterr().out


def test_removing_a_term_passes(repo, monkeypatch):
    monkeypatch.setenv("LEAK_DENYLIST", "")
    change(repo, {"a.md": "SecretModel\n"})
    monkeypatch.setenv("LEAK_DENYLIST", TERMS)
    base = change(repo, {"a.md": "clean\n"})
    assert run(base) == 0


def test_comment_lines_are_not_terms(repo):
    base = change(repo, {"a.md": "private terms\n"})
    assert run(base) == 0


def test_large_file_fails_and_threshold_is_configurable(repo, monkeypatch, capsys):
    monkeypatch.setenv("LEAK_GUARD_MAX_MB", "0.001")
    base = change(repo, {"data.csv": "x" * 2000})
    assert run(base) == 1
    assert "file over" in capsys.readouterr().out


def test_bad_threshold_is_a_usage_error(repo, monkeypatch):
    monkeypatch.setenv("LEAK_GUARD_MAX_MB", "lots")
    base = change(repo, {"a.md": "x\n"})
    assert run(base) == 2


def test_allow_list_from_the_given_ref_skips_type_and_size_only(repo):
    change(repo, {".github/leak-guard-allow.txt": "# ok\nmodels/photo.onnx\n"})
    git(repo, "branch", "default")
    base = change(repo, {"models/photo.onnx": b"\x00"})
    assert run(base, "HEAD", "--allow-ref", "default") == 0
    base = change(repo, {"models/photo.onnx": b"\x01", "models/secretmodel.onnx": b"\x00"})
    assert run(base, "HEAD", "--allow-ref", "default") == 1


def test_a_pull_request_cannot_allow_list_itself(repo):
    git(repo, "branch", "default")
    base = change(repo, {".github/leak-guard-allow.txt": "w.gguf\n", "w.gguf": b"\x00"})
    assert run(base, "HEAD", "--allow-ref", "default") == 1


def test_without_denylist_only_type_and_size_are_checked(repo, monkeypatch, capsys):
    monkeypatch.delenv("LEAK_DENYLIST")
    base = change(repo, {"a.md": "SecretModel\n"})
    assert run(base) == 0
    assert "no LEAK_DENYLIST in this run" in capsys.readouterr().out
    base = change(repo, {"m.pt": b"\x00"})
    assert run(base) == 1


def test_all_zero_base_scans_everything(repo):
    change(repo, {"old.md": "SecretModel\n"})
    assert run("0" * 40) == 1


def test_deleted_and_binary_files_are_fine(repo):
    base = change(repo, {"img.png": bytes(range(256))}, remove=["README.md"])
    assert run(base) == 0


def test_paths_with_spaces_and_unicode(repo, capsys):
    base = change(repo, {"docs/my notes ગુજરાતી.md": "SecretModel\n"})
    assert run(base) == 1
    assert "my notes ગુજરાતી.md" in capsys.readouterr().out


@pytest.mark.parametrize(
    "name, annotated",
    [
        ("odd name, v1's.md", "odd name%2C v1's.md"),
        pytest.param(
            'quoted "name".md',
            'quoted "name".md',
            marks=pytest.mark.skipif(sys.platform == "win32", reason='no " in Windows names'),
        ),
    ],
)
def test_awkward_paths_are_annotated_exactly(repo, capsys, name, annotated):
    base = change(repo, {name: "SecretModel\n"})
    assert run(base) == 1
    assert f"file={annotated},line=1" in capsys.readouterr().out


def test_allow_listed_file_still_gets_the_term_check(repo):
    change(repo, {".github/leak-guard-allow.txt": "notes.txt\n"})
    git(repo, "branch", "default")
    base = change(repo, {"notes.txt": "SecretModel\n"})
    assert run(base, "HEAD", "--allow-ref", "default") == 1


def test_stale_base_uses_the_merge_base(repo, monkeypatch):
    """main drops a term line after the branch is cut; the branch must not be blamed."""
    monkeypatch.setenv("LEAK_DENYLIST", "")
    change(repo, {"old.md": "SecretModel\n"})
    git(repo, "branch", "feature")
    change(repo, {"old.md": "clean\n"})
    main_tip = git(repo, "rev-parse", "HEAD")
    git(repo, "checkout", "-q", "feature")
    change(repo, {"new.md": "fine\n"})
    monkeypatch.setenv("LEAK_DENYLIST", TERMS)
    assert run(main_tip) == 0


@pytest.mark.parametrize("separator", ["\r", "\f", "\v", " ", "\x1c"])
def test_terms_after_odd_line_breaks_are_still_found(repo, separator):
    """str.splitlines() breaks on these; git does not, so nothing may be skipped."""
    base = change(repo, {"a.md": f"harmless{separator}SecretModel here\n".encode()})
    assert run(base) == 1


@pytest.mark.parametrize(
    "payload",
    [
        "report: SecretModel wins".encode("utf-16"),  # Excel-style UTF-16 CSV
        b"%PDF-1.4\x00\x01 (SecretModel) Tj \x00",  # uncompressed PDF text
        b"\x89PNG\x00 tEXt Comment\x00Project-Zephyr \x00",  # image metadata
    ],
)
def test_binary_files_get_a_raw_byte_term_scan(repo, capsys, payload):
    base = change(repo, {"docs/out.bin.dat": payload})
    assert run(base) == 1
    assert "file contains a private term" in capsys.readouterr().out


def test_clean_binary_passes(repo):
    base = change(repo, {"img.dat": bytes(range(256)) * 4})
    assert run(base) == 0


def test_oversized_allow_listed_file_still_gets_the_term_check(repo, monkeypatch):
    monkeypatch.setenv("LEAK_GUARD_MAX_MB", "0.001")
    change(repo, {".github/leak-guard-allow.txt": "big.txt\n"})
    git(repo, "branch", "default")
    base = change(repo, {"big.txt": "x" * 2000 + "\nSecretModel\n"})
    assert run(base, "HEAD", "--allow-ref", "default") == 1
    base = change(repo, {"big.txt": "y" * 2000 + "\n"})
    assert run(base, "HEAD", "--allow-ref", "default") == 0


def test_commit_message_with_a_term_fails(repo, capsys):
    base = git(repo, "rev-parse", "HEAD")
    (repo / "a.md").write_text("clean\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "bench: compare secretmodel vs baseline")
    sha = git(repo, "rev-parse", "HEAD")
    assert run(base) == 1
    out = capsys.readouterr().out
    assert f"commit message of {sha[:12]}" in out
    assert "secretmodel" not in out.lower()


def test_old_commit_messages_outside_the_range_are_ignored(repo):
    (repo / "a.md").write_text("x\n", encoding="utf-8")
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "SecretModel long ago")
    base = change(repo, {"b.md": "fine\n"})
    assert run(base) == 0


def test_pull_request_title_or_body_with_a_term_fails(repo, monkeypatch, capsys):
    base = change(repo, {"a.md": "fine\n"})
    monkeypatch.setenv("PR_BODY", "Benchmarks for Project  Zephyr")
    assert run(base) == 1
    assert "pull request title or description" in capsys.readouterr().out
    monkeypatch.setenv("PR_BODY", "ordinary description")
    monkeypatch.setenv("PR_TITLE", "ci: tidy")
    assert run(base) == 0


@pytest.mark.parametrize(
    "text",
    [
        "Project  Zephyr",
        "project\tzephyr",
        "Project.Zephyr",
        "PROJECT_ZEPHYR",
        "projectzephyr",
        "Project-Zephyr",
    ],
)
def test_long_terms_match_through_spacing_and_punctuation(repo, text):
    base = change(repo, {"a.md": f"see {text} notes\n"})
    assert run(base) == 1


def test_short_terms_do_not_match_across_word_boundaries(repo):
    """'secretmodel' is under MIN_NORMALISED, so 'secret model' is ordinary prose."""
    base = change(repo, {"a.md": "keep the secret model of the city\n"})
    assert run(base) == 0


def test_submodules_are_skipped_not_crashed_on(repo):
    other = repo.parent / "other"
    other.mkdir()
    git(other, "init", "-q", "-b", "main")
    git(
        other,
        "-c",
        "user.email=t@example.invalid",
        "-c",
        "user.name=t",
        "commit",
        "-q",
        "--allow-empty",
        "-m",
        "x",
    )
    base = git(repo, "rev-parse", "HEAD")
    git(
        repo,
        "-c",
        "protocol.file.allow=always",
        "submodule",
        "add",
        "-q",
        str(other),
        "vendor/other",
    )
    git(repo, "commit", "-qm", "add submodule")
    assert run(base) == 0


def test_unknown_base_falls_back_to_scanning_everything(repo, capsys):
    change(repo, {"old.md": "SecretModel\n"})
    assert run("1234567890abcdef1234567890abcdef12345678") == 1
    assert "not in this clone" in capsys.readouterr().out


def test_escape_property():
    assert leak_guard.escape_property("a%b,c:d\re\nf") == "a%25b%2Cc%3Ad%0De%0Af"


def test_unknown_head_is_a_git_error(repo):
    assert run("HEAD", "deadbeef") == 2


@pytest.mark.parametrize("raw, expected", [(None, []), ("", []), ("  A b \n#x\n\nC", ["a b", "c"])])
def test_parse_terms(raw, expected):
    assert leak_guard.parse_terms(raw) == expected


def test_cli_entry_point(repo):
    base = change(repo, {"w.gguf": b"\x00"})
    result = subprocess.run(
        [sys.executable, str(SCRIPT), base, "HEAD"],
        capture_output=True,
        text=True,
        timeout=60,
        check=False,
    )
    assert result.returncode == 1
    assert "::error file=w.gguf::" in result.stdout
