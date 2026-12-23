"""The file of `--resume`: one `--jsonl` run, kept as it goes, so that the
same command can finish it later.

The file is JSON Lines. Line 1 is the run (`open_run()` builds it): the
noun, every input in order and the options that change a result, but no
credential and no account. Each later line is a record exactly as stdout has
it, but for the `interrupted` ones, which hold nothing. A `result` or an
`error` ends its position; an `incomplete` record does not, and its position
runs again.

`open_run()` checks the whole file against the command before anything is
sent and changes it only once it is accepted: a run of another command and a
damaged line are refused, and a last line cut short by a kill or a full disk
is cut off."""

from __future__ import annotations

import contextlib
import json
from collections.abc import Generator, Mapping
from pathlib import Path
from typing import Any, NamedTuple

from agent_discogs.json_output import dumps

_VERSION = 1

# The keys of each kind of record beside `kind`, `position` and `ref`. An
# `incomplete` one may also hold the `result` read in part.
_CONTENT = {"result": "result", "error": "error", "incomplete": "stop_reason"}


class RunFileError(ValueError):
    """The file of `--resume` cannot be used (`invalid_argument`)."""


class _Saved(NamedTuple):
    """What a file holds: each finished position, and whether it is an
    error; where its last whole line ends; whether part of a line follows."""

    done: dict[int, bool]
    end: int
    cut_short: bool


class Run:
    """An accepted run: what is done, and where the next records go."""

    def __init__(self, path: Path, file: Any, saved: _Saved, header: str) -> None:
        self.done: dict[int, bool] = saved.done
        self.cut_short: bool = saved.cut_short
        self._path: Path = path
        self._file: Any = file
        self._header: str = "" if saved.end else header

    def begin(self) -> None:
        """Record a new run, before its first lookup and after what can fail
        without one (no credentials), which leaves a file any run can start."""
        if self._header:
            self.write(self._header)

    def write(self, line: str) -> None:
        """Keep one record, `line` as stdout is about to get it."""
        try:
            self._file.write(line.encode())
            self._file.flush()
        except OSError as e:
            raise _unusable(self._path, e) from e


@contextlib.contextmanager
def open_run(
    path: Path, noun: str, refs: tuple[str, ...], options: Mapping[str, Any]
) -> Generator[Run]:
    """The run of this command in the file at `path`, started when there is
    no file or an empty one. `options` are the ones that change a result, by
    flag. Raises `RunFileError`, the file unchanged, when it holds anything
    else, and when closing it reports a write that did not last."""
    header = {
        "kind": "run",
        "version": _VERSION,
        "noun": noun,
        "refs": list(refs),
        "options": dict(options),
    }
    try:
        if path.exists() and not path.is_file():
            raise RunFileError(f"--resume cannot use {path}: not a regular file.")
        saved = _read(path, header) if path.exists() else _Saved({}, 0, False)
        file = path.open("ab")
        if saved.cut_short:
            file.truncate(saved.end)
    except OSError as e:
        raise _unusable(path, e) from e
    try:
        yield Run(path, file, saved, dumps(header) + "\n")
    except BaseException:
        # A record that did not reach a full disk is still buffered, and
        # closing tries it again. What ends the command is the thing to
        # report: a record lost here runs again, as the next command reads.
        with contextlib.suppress(OSError):
            file.close()
        raise
    try:
        file.close()
    except OSError as e:
        raise _unusable(path, e) from e


def _unusable(path: Path, e: OSError) -> RunFileError:
    return RunFileError(f"--resume cannot use {path}: {e.strerror or e}.")


def _read(path: Path, header: dict[str, Any]) -> _Saved:
    done: dict[int, bool] = {}
    end = 0
    with path.open("rb") as file:
        for number, line in enumerate(file, 1):
            if number == 1:
                _check_header(path, _parse(line), header)
            elif not line.endswith(b"\n"):
                return _Saved(done, end, cut_short=True)
            else:
                _check_record(path, number, _parse(line), header["refs"], done)
            end += len(line)
    return _Saved(done, end, cut_short=False)


def _parse(line: bytes) -> Any:
    """The JSON value of a whole line, None (which no line holds) for
    anything else. That includes what `json.loads` accepts by default: a key
    given twice in an object, whose last value would win, and a bare `NaN`,
    `Infinity` or `-Infinity`."""
    if not line.endswith(b"\n"):
        return None
    try:
        return json.loads(
            line, object_pairs_hook=_unique, parse_constant=_refuse_constant
        )
    # ValueError covers bytes that are not UTF-8 and absurdly long integers.
    except (ValueError, RecursionError):
        return None


def _unique(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    """The object of these pairs, unless it gives a key twice."""
    value = dict(pairs)
    if len(value) != len(pairs):
        raise ValueError("duplicate key")
    return value


def _refuse_constant(name: str) -> None:
    raise ValueError(f"{name} is not JSON")


def _check_header(path: Path, saved: Any, header: dict[str, Any]) -> None:
    if not (
        isinstance(saved, dict)
        and saved.keys() == header.keys()
        and saved["kind"] == "run"
        and _same(saved["version"], _VERSION)
        and isinstance(saved["noun"], str)
        and isinstance(saved["refs"], list)
        and isinstance(saved["options"], dict)
    ):
        raise RunFileError(
            f"{path} is not a run --resume can continue: its first line is not "
            "the one this version writes. Pass another file, or delete this one "
            "to start over."
        )
    difference = _difference(saved, header)
    if difference:
        raise RunFileError(
            f"{path} holds the run of another command: {difference}. Repeat the "
            "command that started it, or pass another file."
        )


def _same(saved: Any, given: Any) -> bool:
    """Whether two JSON values are equal and of the same type: in Python,
    `True == 1`."""
    return json.dumps(saved) == json.dumps(given)


def _difference(saved: dict[str, Any], header: dict[str, Any]) -> str | None:
    """What makes the saved run another one than the command's."""
    if saved["noun"] != header["noun"]:
        return f"it runs 'get {saved['noun']}', not 'get {header['noun']}'"
    then, now = saved["refs"], header["refs"]
    if len(then) != len(now):
        return f"it has {len(then)} inputs, not {len(now)}"
    for position, (old, new) in enumerate(zip(then, now, strict=True), 1):
        if not _same(old, new):
            return f"its input {position} is {old}, not {new}"
    was, given = saved["options"], header["options"]
    flags = sorted(
        flag
        for flag in was.keys() | given.keys()
        if not (flag in was and flag in given and _same(was[flag], given[flag]))
    )
    return f"its options differ ({', '.join(flags)})" if flags else None


def _check_record(
    path: Path, number: int, record: Any, refs: list[str], done: dict[int, bool]
) -> None:
    """Add a finished position to `done`, or refuse the line."""
    problem = _problem(record, refs, done)
    if problem:
        raise RunFileError(
            f"{path}: line {number} {problem}. Delete the line to run its input "
            "again, or pass another file to start over."
        )
    if record["kind"] != "incomplete":
        done[record["position"]] = record["kind"] == "error"


def _problem(record: Any, refs: list[str], done: dict[int, bool]) -> str | None:
    if not _is_record(record):
        return "is not a record"
    position = record["position"]
    if type(position) is not int or not 1 <= position <= len(refs):
        return "has no position of this run"
    if record.get("ref") != refs[position - 1]:
        return f"does not name input {position}, {refs[position - 1]}"
    if position in done:
        return f"repeats input {position}, which an earlier line finished"
    return None


def _is_record(record: Any) -> bool:
    """Whether a value has the shape of a record of its kind, and nothing
    of another: a partial result has a `stop_reason`, so it is no `result`."""
    if not isinstance(record, dict) or not isinstance(record.get("kind"), str):
        return False
    kind = record["kind"]
    keys = record.keys() - ({"result"} if kind == "incomplete" else set())
    if keys != {"kind", "position", "ref", _CONTENT.get(kind)}:
        return False
    if kind == "incomplete":
        partial = isinstance(record.get("result", {}), dict)
        return partial and isinstance(record["stop_reason"], str)
    content = record[kind]
    return isinstance(content, dict) and (
        kind == "result"
        or all(isinstance(content.get(key), str) for key in ("code", "message"))
    )
