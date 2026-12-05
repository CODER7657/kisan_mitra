#!/usr/bin/env python3
"""Keep model weights, oversized files and private terms out of this repository.

    python3 .github/scripts/leak_guard.py BASE HEAD [--allow-ref REF]

Checks every file added or changed between BASE and HEAD:

- model files (weights, adapters, checkpoints) by extension;
- files over LEAK_GUARD_MAX_MB (default 20);
- added lines and file paths containing a term from LEAK_DENYLIST (newline-separated,
  case-insensitive, `#` comments allowed). The terms come from a repository secret and
  are never printed: a finding names the file and line, not the term.

Paths listed in `.github/leak-guard-allow.txt` skip the extension and size checks (never
the term check). The list is read from --allow-ref (the default branch in CI), so a pull
request can't allow-list its own file.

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
    ".safetensors", ".gguf", ".ggml", ".bin", ".pt", ".pth", ".onnx", ".tflite",
    ".ckpt", ".h5", ".keras", ".pkl", ".joblib", ".npz", ".mlmodel", ".pte",
)
ALLOW_FILE = ".github/leak-guard-allow.txt"
EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
ZERO_SHA = re.compile(r"^0+$")
HUNK = re.compile(r"^@@ -\d+(?:,\d+)? \+(\d+)(?:,\d+)? @@")


class GitError(RuntimeError):
    pass


@dataclass(frozen=True)
class Finding:
    kind: str
    path: str
    line: int | None = None

    def annotation(self) -> str:
        where = f"file={escape_property(self.path)}" + (f",line={self.line}" if self.line else "")
        return f"::error {where}::leak-guard: {self.kind}"


def escape_property(value: str) -> str:
    """Workflow-command escaping, so a path with `,` or `:` still names the right file."""
    for raw, encoded in (("%", "%25"), ("\r", "%0D"), ("\n", "%0A"), (":", "%3A"), (",", "%2C")):
        value = value.replace(raw, encoded)
    return value


def git(*args: str) -> str:
    result = subprocess.run(
        ["git", "--literal-pathspecs", "-c", "core.quotepath=off", *args],
        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120, check=False,
    )
    if result.returncode != 0:
        raise GitError(f"git {' '.join(args)}: {result.stderr.strip()}")
    return result.stdout


def resolve_base(base: str, head: str) -> str:
    """Where HEAD's changes start.

    A push that creates a branch reports an all-zero `before`: compare with nothing.
    Otherwise use the merge-base, so commits that landed on the base after the branch
    was cut are not mistaken for the branch's own changes.
    """
    if not base or ZERO_SHA.match(base):
        return EMPTY_TREE
    return git("merge-base", base, head).strip()


def parse_terms(raw: str | None) -> list[str]:
    terms = []
    for line in (raw or "").splitlines():
        term = line.strip()
        if term and not term.startswith("#"):
            terms.append(term.casefold())
    return terms


def parse_allow(raw: str) -> set[str]:
    return {
        line.strip() for line in raw.splitlines()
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


def changed_files(base: str, head: str) -> list[str]:
    out = git("diff", "--name-only", "--no-renames", "--diff-filter=ACMR", "-z", base, head)
    return [p for p in out.split("\0") if p]


def blob_size(head: str, path: str) -> int:
    return int(git("cat-file", "-s", f"{head}:{path}").strip())


def added_lines(base: str, head: str, path: str):
    """(line number in HEAD, text) for every added line of one file; none for binaries.

    One diff per file, addressed by its exact path, so names with spaces, quotes or
    non-ASCII characters never have to be parsed back out of diff headers.
    """
    diff = git("diff", "--no-color", "--no-ext-diff", "--no-textconv", "--no-renames",
               "-U0", base, head, "--", path)
    lineno, in_hunk = 0, False
    for line in diff.splitlines():
        if line.startswith("@@"):
            match = HUNK.match(line)
            lineno, in_hunk = (int(match.group(1)), True) if match else (0, False)
        elif in_hunk and line.startswith("+"):
            yield lineno, line[1:]
            lineno += 1


def check(base: str, head: str, terms: list[str], allow: set[str], max_bytes: int) -> list[Finding]:
    base = resolve_base(base, head)
    findings: list[Finding] = []
    for path in changed_files(base, head):
        lowered = path.casefold()
        if any(t in lowered for t in terms):
            findings.append(Finding("file path contains a private term", path))
        oversized = blob_size(head, path) > max_bytes
        if path not in allow:
            if lowered.endswith(WEIGHT_EXTENSIONS):
                findings.append(Finding("model file (weights, adapter or checkpoint)", path))
            elif oversized:
                findings.append(Finding(f"file over {max_bytes / (1024 * 1024):g} MB", path))
        if terms and not oversized:
            for lineno, text in added_lines(base, head, path):
                if any(t in text.casefold() for t in terms):
                    findings.append(Finding("added line contains a private term", path, lineno))
    return findings


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("base")
    parser.add_argument("head")
    parser.add_argument("--allow-ref", help="read the allow-list from this ref")
    args = parser.parse_args(argv)

    terms = parse_terms(os.environ.get("LEAK_DENYLIST"))
    try:
        max_bytes = int(float(os.environ.get("LEAK_GUARD_MAX_MB", "20")) * 1024 * 1024)
        if max_bytes <= 0:
            raise ValueError
    except ValueError:
        print("leak-guard: LEAK_GUARD_MAX_MB must be a positive number", file=sys.stderr)
        return 2
    if not terms:
        print("::warning::leak-guard: no LEAK_DENYLIST here (Dependabot run, or a repo "
              "that keeps no denylist); only file type and size were checked")

    try:
        findings = check(args.base, args.head, terms, read_allow(args.allow_ref), max_bytes)
    except (GitError, subprocess.TimeoutExpired, ValueError) as error:
        print(f"leak-guard: {error}", file=sys.stderr)
        return 2

    for finding in findings:
        print(finding.annotation())
    if findings:
        print(f"leak-guard: {len(findings)} finding(s). Remove them; ask the repo owner "
              "before allow-listing a file.")
        return 1
    print("leak-guard: clean")
    return 0


if __name__ == "__main__":
    sys.exit(main())
