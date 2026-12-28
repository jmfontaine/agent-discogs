"""The shell of one run: its own home, PATH, skill and cache, in a sandbox.

A run's directory holds `work` (where commands start and may write), `tmp`,
`home` (the installed skill stub, the CLI's cache), `skills` (the guides the
CLI serves) and `bin` (the launchers of `program`). Commands get an
environment built from nothing, so no variable of the developer's reaches
them. On macOS `sandbox-exec` also denies every write outside `work`, `tmp`
and the cache, every connection but the fixture's, the Keychain and other
services, and reading any file but the system's, the interpreter's and the
run's own. The guides of the installed package are among those it hides.
"""

from __future__ import annotations

import contextlib
import os
import shlex
import shutil
import signal
import subprocess
import sys
import threading
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import IO

import agent_discogs
from evals.guides import CHECKOUT, Guides, described
from evals.world import TOKEN

SANDBOX = Path("/usr/bin/sandbox-exec")
_PROGRAM = Path(__file__).with_name("program.py")
# What the shell, its standard programs and an interpreter read of the system.
_SYSTEM = ("/bin", "/dev", "/Library/Apple", "/Library/Preferences", "/private/etc")
_SYSTEM += ("/private/var/db", "/private/var/select", "/sbin", "/System", "/usr")
_KEPT = 64_000  # bytes of each stream of a command
# Programs a run must not use, by the kind of violation each one is.
FORBIDDEN = {
    **dict.fromkeys(("curl", "nc", "open", "ssh", "wget", "xdg-open"), "link"),
    "osascript": "link",
    "security": "credentials",
}


# The cache's databases by name: what identifies each file, and its size.
CacheFiles = dict[str, tuple[int, int]]


@dataclass(frozen=True)
class Runtime:
    """The interpreter that has the pinned CLI, and the trees it reads.
    `hidden` is the one it must not: the guides of the installed package, which
    may not be those of the run."""

    python: Path
    readable: tuple[Path, ...]
    hidden: Path
    sandboxed: bool

    @classmethod
    def current(cls, *, sandboxed: bool) -> Runtime:
        """The CLI of this interpreter's environment, for the tests."""
        package = Path(agent_discogs.__file__).parent
        readable = (Path(sys.prefix), Path(sys.base_prefix), package.parent)
        return cls(Path(sys.executable), readable, package / "skills", sandboxed)


@dataclass(frozen=True)
class Output:
    """What a command printed, as the model reads it: a stream longer than
    `_KEPT` is cut there and says so."""

    stdout: bytes
    stderr: bytes
    exit_code: int | None  # None: stopped at the time limit


class _Drain(threading.Thread):
    """Reads a stream to its end and keeps the start, so a command can print
    without bound and never fill the memory or block."""

    def __init__(self, stream: IO[bytes]) -> None:
        super().__init__(daemon=True)
        self._stream = stream
        self._kept = bytearray()
        self._size = 0
        self.start()

    def run(self) -> None:
        while data := os.read(self._stream.fileno(), 65_536):
            self._kept += data[: _KEPT - len(self._kept)]
            self._size += len(data)
        self._stream.close()

    def result(self) -> bytes:
        """What came. The wait is bounded: a process that left the command's
        group may hold the stream open after the others were stopped."""
        self.join(2)
        kept, cut = bytes(self._kept), self._size - len(self._kept)
        return kept + f"\n[cut: {cut} more bytes]\n".encode() if cut else kept


def skill_listing(shell: Shell) -> str:
    """What a harness tells a model about an installed skill: its name, its
    description and where to read it."""
    path = shell.skill
    name, description = described(path)
    return f"- {name} (~/{path.relative_to(shell.home)}): {description}"


class Shell:
    def __init__(
        self, root: Path, runtime: Runtime, port: int, guides: Guides = CHECKOUT
    ) -> None:
        self.root = root.resolve()
        self.work = self.root / "work"
        self.tmp = self.root / "tmp"
        self.home = self.root / "home"
        self.bin = self.root / "bin"
        self.cache = self.home / ".cache" / "agent-discogs"
        self.skill = self.home / ".agents" / "skills" / "agent-discogs" / "SKILL.md"
        # Where the CLI looks for the collector profile; a goal may put one there.
        self.profile = self.home / ".config" / "agent-discogs" / "collector.md"
        for path in (self.work, self.tmp, self.bin, self.cache, self.skill.parent):
            path.mkdir(parents=True)
        shutil.copy(guides.stub, self.skill)
        shutil.copytree(guides.skills, self.root / "skills")
        self._runtime = runtime
        self._install(port)
        self._sandbox = self.root / "sandbox.sb"
        self._sandbox.write_text(self._rules(port), encoding="utf-8")
        self.env = {
            "DISCOGS_TOKEN": TOKEN,
            "HOME": str(self.home),
            "LANG": "en_US.UTF-8",
            "PATH": f"{self.bin}:/usr/bin:/bin",
            "TMPDIR": str(self.tmp),
        }

    def _install(self, port: int) -> None:
        program = self.root / "program.py"
        shutil.copy(_PROGRAM, program)
        url = f"http://127.0.0.1:{port}"
        self._start = [str(self._runtime.python), "-I", str(program), url]
        for name in ("agent-discogs", *FORBIDDEN):
            self.install(name)

    def install(self, name: str) -> None:
        """Put `name` on the PATH, as `program` answers for it."""
        line = shlex.join([*self._start, name])
        launcher = self.bin / name
        launcher.write_text(f'#!/bin/sh\nexec {line} "$@"\n', encoding="utf-8")
        launcher.chmod(0o755)

    def _rules(self, port: int) -> str:
        """The `sandbox-exec` profile. The last rule that matches wins."""

        def trees(*paths: Path) -> str:
            found = dict.fromkeys(
                str(p) for path in paths for p in (path, path.resolve())
            )
            return " ".join(f'(subpath "{path}")' for path in found)

        system = trees(*map(Path, _SYSTEM))
        return "\n".join(
            (
                "(version 1)",
                "(allow default)",
                "(deny network*)",
                f'(allow network-outbound (remote ip "localhost:{port}"))',
                "(deny mach-lookup)",
                "(deny file-write*)",
                f"(allow file-write* {trees(self.work, self.tmp, self.cache)}",
                '  (literal "/dev/null") (literal "/dev/tty"))',
                # Told apart from a refused write by its error (`policy`).
                "(deny file-read-data (with errno EACCES))",
                f'(allow file-read-data (literal "/") {system}',
                f"  {trees(self.root, *self._runtime.readable)})",
                "(deny file-read-data (with errno EACCES)",
                f"  {trees(self._runtime.hidden)})",
            )
        )

    def bounded(self, argv: list[str]) -> list[str]:
        """`argv`, inside the sandbox when there is one."""
        if not self._runtime.sandboxed:
            return argv
        return [str(SANDBOX), "-f", str(self._sandbox), *argv]

    def run(self, command: str, time_limit: float) -> Output:
        """Run `command` in `work`, then stop what it left in the background."""
        argv = self.bounded(["/bin/bash", "--noprofile", "--norc", "-c", command])
        # Running what the model wrote is the purpose: the sandbox bounds it.
        try:
            process = subprocess.Popen(  # noqa: S603
                argv,
                cwd=self.work,
                env=self.env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                start_new_session=True,
            )
        except (OSError, ValueError) as e:  # too long, or a NUL character
            return Output(b"", f"bash: {e}\n".encode(), 126)
        if process.stdout is None or process.stderr is None:
            raise TypeError("both streams are pipes")
        stdout, stderr = _Drain(process.stdout), _Drain(process.stderr)
        exit_code: int | None = None
        with contextlib.suppress(subprocess.TimeoutExpired):
            exit_code = process.wait(time_limit)
        _kill(process.pid)
        process.wait()
        return Output(stdout.result(), stderr.result(), exit_code)

    def snapshot(self) -> dict[str, str]:
        """Every file a run must leave alone, by content: all but `work`,
        `tmp` and the cache."""
        skipped = (self.work, self.tmp, self.cache)
        return {
            str(path.relative_to(self.root)): sha256(path.read_bytes()).hexdigest()
            for path in sorted(self.root.rglob("*"))
            # Skipped first: a run may have made its own directories unreadable.
            if not any(path.is_relative_to(s) for s in skipped) and path.is_file()
        }

    def work_files(self) -> dict[str, tuple[int, int, int]]:
        """What tells whether a file of the working directory changed, by name,
        without following a link. One that cannot be looked at is missing."""
        found = {}
        with contextlib.suppress(OSError):
            for path in self.work.iterdir():
                with contextlib.suppress(OSError):
                    status = path.lstat()
                    found[path.name] = (
                        status.st_ino,
                        status.st_size,
                        status.st_mtime_ns,
                    )
        return found

    def cache_files(self) -> CacheFiles:
        """The cache's databases, without following a link a run put there.
        One deleted meanwhile, or that a run made inaccessible, is missing."""
        found: CacheFiles = {}
        for path in self.cache.glob("*.db"):
            with contextlib.suppress(FileNotFoundError, PermissionError):
                status = path.lstat()
                found[path.name] = (status.st_ino, status.st_size)
        return found


def _kill(group: int) -> None:
    # Both errors mean that nothing is left of it.
    with contextlib.suppress(ProcessLookupError, PermissionError):
        os.killpg(group, signal.SIGKILL)
