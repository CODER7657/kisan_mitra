#!/usr/bin/env python3
"""Keep model weights, oversized files and private terms out of this repository.

    python3 .github/scripts/leak_guard.py BASE HEAD [--allow-ref REF]

Checks everything BASE..HEAD adds (BASE is reduced to the merge-base first):

- model files (weights, adapters, checkpoints) by extension;
- files over LEAK_GUARD_MAX_MB (default 20);
- private terms from LEAK_DENYLIST (newline-separated, case-insensitive, `#` comments
  allowed) in file paths, added lines of text files, the raw bytes of binary and
  oversized files (as UTF-8 and UTF-16), commit messages, and the pull request title
  and body (env PR_TITLE, PR_BODY). Long terms also match with spacing and punctuation
  removed, so "Foo  Bar" and "Foo.Bar" hit "foo bar". The terms come from a secret and
  are never printed: a finding names the file and line or the commit, not the term.
  Not covered: text inside compressed formats (docx, xlsx, zipped or deflated PDF).

Paths listed in `.github/leak-guard-allow.txt` skip the extension and size checks, never
the term check. The list is read from --allow-ref (the default branch in CI), so a pull
request can't allow-list its own file. Submodule entries are skipped.

Exit codes: 0 clean, 1 findings, 2 usage or git error.
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from dataclasses import dataclass

WEIGHT_EXTENSIONS = (
    ".safetensors",
    ".gguf",
    ".ggml",
    ".bin",
    ".pt",
    ".pth",
    ".onnx",
    ".tflite",
    ".ckpt",
    ".h5",
    ".keras",
    ".pkl",
    ".joblib",
    ".npz",
    ".mlmodel",
    ".pte",
)
ALLOW_FILE = ".github/leak-guard-allow.txt"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
ZERO_SHA = re.compile(r"^0+$")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")
GITLINK = "160000"
# Terms at least this long (after normalising) also match with separators removed.
# Shorter ones would hit across word boundaries in ordinary prose.
MIN_NORMALISED = 12
# Raw-byte scans above this size are skipped with a warning (memory on the runner).
MAX_RAW_SCAN = 512 * 1024 * 1024


class GitError(RuntimeError):
    pass


@dataclass(frozen=True)
class Finding:
    kind: str
    path: str = ""
    line: int | None = None

    def annotation(self) -> str:
        if not self.path:
            return f"::error::leak-guard: {self.kind}"
        where = f"file={escape_property(self.path)}" + (f",line={self.line}" if self.line else "")
        return f"::error {where}::leak-guard: {self.kind}"


def escape_property(value: str) -> str:
    """Workflow-command escaping, so a path with `,` or `:` still names the right file."""
    for raw, encoded in (("%", "%25"), ("\r", "%0D"), ("\n", "%0A"), (":", "%3A"), (",", "%2C")):
        value = value.replace(raw, encoded)
    return value


def git_bytes(*args: str) -> bytes:
    result = subprocess.run(
        ["git", "--literal-pathspecs", "-c", "core.quotepath=off", *args],
        capture_output=True,
        timeout=120,
        check=False,
    )
    if result.returncode != 0:
        stderr = result.stderr.decode("utf-8", "replace").strip()
        raise GitError(f"git {' '.join(args)}: {stderr}")
    return result.stdout


def git(*args: str) -> str:
    return git_bytes(*args).decode("utf-8", "replace")


def normalise(text: str) -> str:
    return re.sub(r"[\W_]+", "", text.casefold())


def parse_terms(raw: str | None) -> list[str]:
    terms = []
    for line in (raw or "").splitlines():
        term = line.strip()
        if term and not term.startswith("#"):
            terms.append(term.casefold())
    return terms


class Terms:
    """Case-insensitive matching; long terms also match with separators removed."""

    def __init__(self, raw: str | None):
        self.plain = parse_terms(raw)
        self.joined = sorted({n for n in map(normalise, self.plain) if len(n) >= MIN_NORMALISED})
        self.encoded = [
            form
            for t in self.plain
            if t.isascii()
            for form in (t.encode("utf-8"), t.encode("utf-16-le"))
        ]

    def __bool__(self) -> bool:
        return bool(self.plain)

    def in_text(self, text: str) -> bool:
        lowered = text.casefold()
        if any(t in lowered for t in self.plain):
            return True
        if self.joined:
            squeezed = normalise(text)
            return any(t in squeezed for t in self.joined)
        return False

    def in_bytes(self, data: bytes) -> bool:
        lowered = data.lower()  # ASCII letters only, which is also right for UTF-16LE
        return any(t in lowered for t in self.encoded) or self.in_text(
            data.decode("utf-8", "ignore")
        )


def parse_allow(raw: str) -> set[str]:
    return {
        line.strip()
        for line in raw.splitlines()
        if line.strip() and not line.strip().startswith("#")
    }


def read_allow(ref: str | None) -> set[str]:
    if ref:
        try:
            return parse_allow(git("show", f"{ref}:{ALLOW_FILE}"))
        except GitError:
            return set()
    try:
        with open(ALLOW_FILE, encoding="utf-8") as handle:
            return parse_allow(handle.read())
    except FileNotFoundError:
        return set()


def resolve_base(base: str, head: str) -> str:
    """Where HEAD's changes start.

    A push that creates a branch reports an all-zero `before`: compare with nothing.
    Otherwise use the merge-base, so commits that landed on the base after the branch
    was cut are not mistaken for the branch's own changes. If BASE is unknown here (a
    force-push left it orphaned), scan everything rather than nothing.
    """
    if not base or ZERO_SHA.match(base):
        return EMPTY_TREE
    try:
        return git("merge-base", base, head).strip()
    except GitError:
        print(
            f"::warning::leak-guard: base {base[:12]} is not in this clone; "
            "checking the whole tree instead"
        )
        return EMPTY_TREE


def changed_files(base: str, head: str) -> list[tuple[str, bool]]:
    """(path, is_binary) for added or changed files, submodules left out."""
    raw = git(
        "diff", "--raw", "-z", "--no-renames", "--diff-filter=ACMR", "--no-abbrev", base, head
    ).split("\0")
    paths = [
        raw[i + 1]
        for i in range(0, len(raw) - 1, 2)
        if raw[i].startswith(":") and raw[i].split()[1] != GITLINK
    ]
    numstat = git(
        "diff", "--numstat", "-z", "--no-renames", "--no-textconv", "--diff-filter=ACMR", base, head
    ).split("\0")
    binary = {entry.split("\t", 2)[2] for entry in numstat if entry.startswith("-\t-\t")}
    return [(path, path in binary) for path in paths]


def blob_size(head: str, path: str) -> int:
    return int(git("cat-file", "-s", f"{head}:{path}").strip())


def added_lines(base: str, head: str, path: str):
    """(line number in HEAD, text) for every added line of one text file.

    One diff per file, addressed by its exact path, so names with spaces, quotes or
    non-ASCII characters never have to be parsed back out of diff headers. Split on
    "\\n" only: str.splitlines() also breaks on \\r, \\f and U+2028, and the piece after
    such a break would not start with "+" and would go unchecked.
    """
    diff = git(
        "diff",
        "--no-color",
        "--no-ext-diff",
        "--no-textconv",
        "--no-renames",
        "-U0",
        base,
        head,
        "--",
        path,
    )
    lineno, in_hunk = 0, False
    for line in diff.split("\n"):
        if line.startswith("@@"):
            match = HUNK.match(line)
            lineno, in_hunk = (int(match.group(1)), True) if match else (0, False)
        elif in_hunk and line.startswith("+"):
            yield lineno, line[1:]
            lineno += 1


def commit_messages(base: str, head: str):
    revs = [head] if base == EMPTY_TREE else [f"{base}..{head}"]
    out = git("log", "--format=%H%x00%B%x1e", *revs)
    for record in out.split("\x1e"):
        sha, _, message = record.strip("\n").partition("\0")
        if sha:
            yield sha, message


def check(
    base: str, head: str, terms: Terms, allow: set[str], max_bytes: int, pr_text: str = ""
) -> list[Finding]:
    base = resolve_base(base, head)
    findings: list[Finding] = []
    for path, is_binary in changed_files(base, head):
        if terms and terms.in_text(path):
            findings.append(Finding("file path contains a private term", path))
        size = blob_size(head, path)
        oversized = size > max_bytes
        if path not in allow:
            if path.casefold().endswith(WEIGHT_EXTENSIONS):
                findings.append(Finding("model file (weights, adapter or checkpoint)", path))
            elif oversized:
                findings.append(Finding(f"file over {max_bytes / (1024 * 1024):g} MB", path))
        if not terms:
            continue
        if is_binary or oversized:
            if size > MAX_RAW_SCAN:
                print(
                    f"::warning file={escape_property(path)}::leak-guard: too large to "
                    "scan for terms"
                )
            elif terms.in_bytes(git_bytes("cat-file", "blob", f"{head}:{path}")):
                findings.append(Finding("file contains a private term", path))
        else:
            for lineno, text in added_lines(base, head, path):
                if terms.in_text(text):
                    findings.append(Finding("added line contains a private term", path, lineno))
    if terms:
        for sha, message in commit_messages(base, head):
            if terms.in_text(message):
                findings.append(Finding(f"commit message of {sha[:12]} contains a private term"))
        if pr_text and terms.in_text(pr_text):
            findings.append(Finding("pull request title or description contains a private term"))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base")
    parser.add_argument("head")
    parser.add_argument("--allow-ref", help="read the allow-list from this ref")
    args = parser.parse_args(argv)

    terms = Terms(os.environ.get("LEAK_DENYLIST"))
    try:
        max_bytes = int(float(os.environ.get("LEAK_GUARD_MAX_MB", "20")) * 1024 * 1024)
        if max_bytes <= 0:
            raise ValueError
    except ValueError:
        print("leak-guard: LEAK_GUARD_MAX_MB must be a positive number", file=sys.stderr)
        return 2
    if not terms:
        print(
            "::warning::leak-guard: no LEAK_DENYLIST in this run (a pull request run, whose "
            "terms leak-guard-terms checks); only file type and size were checked"
        )
    pr_text = "\n".join(os.environ.get(k, "") for k in ("PR_TITLE", "PR_BODY")).strip()

    try:
        findings = check(
            args.base, args.head, terms, read_allow(args.allow_ref), max_bytes, pr_text
        )
    except (GitError, subprocess.TimeoutExpired, ValueError) as error:
        print(f"leak-guard: {error}", file=sys.stderr)
        return 2

    for finding in findings:
        print(finding.annotation())
    if findings:
        print(
            f"leak-guard: {len(findings)} finding(s). Remove them; ask the repo owner "
            "before allow-listing a file. A term in a commit message needs that commit "
            "reworded (rebase), not a new commit."
        )
        return 1
    print("leak-guard: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
