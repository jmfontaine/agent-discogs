"""Reproduce the published token counts, or publish new ones.

Run it through `just benchmark-tokens-setup` (once, online) and `just
benchmark-tokens` (offline). Exit 0: every answer is right and the counts are
the published ones. Exit 1: a wrong answer, or other counts.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import sys
from importlib.metadata import version

import tiktoken  # ty: ignore[import-not-found]  # only in this benchmark's environment

from benchmarks.token_savings.measure import (
    HERE,
    IsolationError,
    measure,
    source_digest,
)
from benchmarks.token_savings.score import Json, failures, render

ENCODING = "o200k_base"
VOCABULARY_SHA256 = "446a9538cb6c348e3516120d7c08b09f57c36495e2acfffe59a5bf8b0cfb1a2d"
# tiktoken names the file after the SHA-1 of the URL it downloads it from.
ASSETS = HERE / ".assets"
VOCABULARY = ASSETS / "fb374d419588a4632f3f557e76b4b70aebbca790"
RESULTS = HERE / "results.json"
README = HERE / "README.md"
BEGIN, END = "<!-- results: begin -->\n", "<!-- results: end -->\n"


def _provisioned() -> bool:
    """Whether the asset directory holds the pinned vocabulary."""
    return VOCABULARY.is_file() and (
        hashlib.sha256(VOCABULARY.read_bytes()).hexdigest() == VOCABULARY_SHA256
    )


def _tokenizer() -> tiktoken.Encoding:
    """The pinned encoding. tiktoken reads the vocabulary from the asset
    directory, and downloads it there when it is missing or damaged."""
    os.environ["TIKTOKEN_CACHE_DIR"] = str(ASSETS)
    return tiktoken.get_encoding(ENCODING)


def _refuse_network(event: str, args: tuple[object, ...]) -> None:
    if event in ("socket.connect", "socket.getaddrinfo", "socket.sendto"):
        msg = f"{event} {args[1:]}: the benchmark sends no real request"
        raise IsolationError(msg)


def _stamp() -> Json:
    """What was measured, and with what."""
    return {
        "agent-discogs": {
            "version": version("agent-discogs"),
            "source_sha256": source_digest(),
        },
        "discogs-sdk": version("discogs-sdk"),
        "python": ".".join(platform.python_version_tuple()[:2]),
        "tokenizer": {
            "package": "tiktoken",
            "version": version("tiktoken"),
            "encoding": ENCODING,
            "vocabulary_sha256": VOCABULARY_SHA256,
        },
    }


def _readme(tables: str) -> str:
    """`README.md` with `tables` between its markers."""
    before, rest = README.read_text(encoding="utf-8").split(BEGIN)
    _, after = rest.split(END)
    return f"{before}{BEGIN}\n{tables}\n{END}{after}"


def main() -> int:
    parser = argparse.ArgumentParser(prog="benchmarks.token_savings")
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--setup", action="store_true", help="fetch the vocabulary")
    mode.add_argument("--write", action="store_true", help="publish the counts")
    args = parser.parse_args()
    if args.setup:
        _tokenizer()
    if not _provisioned():
        print(
            f"No verified {ENCODING} vocabulary: run `just benchmark-tokens-setup`.",
            file=sys.stderr,
        )
        return 1
    if args.setup:
        print(f"{ENCODING} vocabulary verified: `just benchmark-tokens` runs offline.")
        return 0
    sys.addaudithook(_refuse_network)
    encoding = _tokenizer()
    expected = json.loads((HERE / "expected.json").read_text(encoding="utf-8"))
    results: Json = {
        "measured": _stamp(),
        **measure(lambda text: len(encoding.encode_ordinary(text)), expected),
    }
    tables = render(results)
    print(tables)
    if failed := failures(results["tasks"]):
        print("Wrong answers, so no overall saving:", *failed, sep="\n  ")
        return 1
    document = json.dumps(results, indent=2, ensure_ascii=False) + "\n"
    if args.write:
        RESULTS.write_text(document, encoding="utf-8")
        README.write_text(_readme(tables), encoding="utf-8")
        print("Published to results.json and README.md.")
        return 0
    stale = [
        path.name
        for path, text in ((RESULTS, document), (README, _readme(tables)))
        if path.read_text(encoding="utf-8") != text
    ]
    if stale:
        print(f"These counts are not the published ones: {', '.join(stale)}.")
        return 1
    print(f"All {len(results['corruptions'])} corrupted answers were rejected.")
    print("These counts are the published ones.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
