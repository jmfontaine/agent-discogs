"""The questions, and how each path asks and answers them.

A path has a plan, which runs commands and may read only what they print, and
a reader, which turns the printed texts into the answer. Neither sees `world`:
the only facts they hold are those the question states. The expected answers
are literals in `expected.json`, which no code here writes.

Normalization, the same for both paths: an answer is text and lists of text,
numbers included; a year Discogs leaves out is `""`; a label and its catalog
number are one text, `Label CATNO`, since CLI rows print them so; rows are
sorted by id, except where the question asks for an order. An answer also
holds what shows that a row belongs in it (id, title, country, format).
"""

from __future__ import annotations

import json
import re
import shlex
from collections.abc import Callable
from typing import Any, NamedTuple
from urllib.parse import urlencode

# Runs one command and returns the result it printed (stdout, or the body).
Run = Callable[[str], str]
Answer = dict[str, Any]
# Corrupts the body of one request in place; returns whether it did.
Corrupt = Callable[[str, dict[str, Any]], bool]


class Path(NamedTuple):
    plan: Callable[[Run], None]
    read: Callable[[list[str]], Answer]


class Task(NamedTuple):
    id: str
    question: str
    direct: Path
    cli: Path
    # The bundled guides the CLI's own instructions have an agent load first.
    guides: tuple[str, ...]
    # What must make both paths fail, by name.
    corruptions: dict[str, Corrupt]


def curl(path: str, **params: object) -> str:
    """The shell command of a direct request. Discogs asks every client for a
    User-Agent of its own, and for credentials to search."""
    query = f"?{urlencode(params)}" if params else ""
    return (
        'curl -s -A "record-helper/1.0" '
        '-H "Authorization: Discogs token=$DISCOGS_TOKEN" '
        f'"https://api.discogs.com{path}{query}"'
    )


def _groups(pattern: str, text: str) -> tuple[str, ...]:
    """The groups of the one line of `text` that `pattern` matches whole, an
    unmatched group as `""`."""
    found = [match for line in text.splitlines() if (match := _match(pattern, line))]
    if len(found) != 1:
        msg = f"{len(found)} lines match {pattern!r}"
        raise ValueError(msg)
    return found[0]


def _match(pattern: str, line: str) -> tuple[str, ...] | None:
    match = re.fullmatch(pattern, line)
    return match and match.groups(default="")


def _rows(pattern: str, text: str) -> list[list[str]]:
    """The groups of every line of `text` that starts with a ref. A row that
    `pattern` does not match raises: skipping it would hide a result."""
    rows = []
    for line in text.splitlines():
        if line.startswith("@"):
            groups = _match(pattern, line)
            if groups is None:
                msg = f"unreadable row: {line}"
                raise ValueError(msg)
            rows.append(list(groups))
    return rows


# 1. One release.

_RELEASE = 90000001


def _direct_release(run: Run) -> None:
    run(curl(f"/releases/{_RELEASE}"))


def _read_direct_release(results: list[str]) -> Answer:
    body = json.loads(results[0])
    [label], [form] = body["labels"], body["formats"]
    return {
        "id": str(body["id"]),
        "title": body["title"],
        "artists": [artist["name"] for artist in body["artists"]],
        "label": f"{label['name']} {label['catno']}",
        "format": [form["name"], *form["descriptions"]],
        "country": body["country"],
        "year": str(body["year"]),
        "genres": body["genres"],
        "styles": body["styles"],
        "tracklist": [
            [track["position"], track["title"], track["duration"]]
            for track in body["tracklist"]
        ],
    }


def _cli_release(run: Run) -> None:
    run(f"agent-discogs get release @r{_RELEASE}")


def _read_cli_release(results: list[str]) -> Answer:
    head, tracklist = results[0].split("\nTracklist:\n")
    release, title, artist, year = _groups(
        r'@r(\d+) \[release\] "(.+)" by (.+) \[@a\d+\] \((\d{4})\)', head
    )
    label, catno = _groups(r"Label: (.+) \[@l\d+\] \((.+)\)", head)
    form, details = _groups(r"Format: (.+) \((.+)\)", head)
    (country,) = _groups(r"Country: (.+?)(?: · .*)?", head)
    (genres,) = _groups(r"Genres: (.+)", head)
    (styles,) = _groups(r"Styles: (.+)", head)
    return {
        "id": release,
        "title": title,
        "artists": [artist],
        "label": f"{label} {catno}",
        "format": [form, *details.split(", ")],
        "country": country,
        "year": year,
        "genres": genres.split("; "),
        "styles": styles.split("; "),
        "tracklist": [
            list(_groups(r" *(\S+)\. (.+?)(?: \((\d+:\d\d)\))?", line))
            for line in tracklist.splitlines()
            if line
        ],
    }


def _drop_track(path: str, body: dict[str, Any]) -> bool:
    return path.startswith("/releases/") and bool(body["tracklist"].pop(6))


def _change_duration(path: str, body: dict[str, Any]) -> bool:
    if not path.startswith("/releases/"):
        return False
    body["tracklist"][6]["duration"] = "3:40"
    return True


def _other_release(path: str, body: dict[str, Any]) -> bool:
    if not path.startswith("/releases/"):
        return False
    body["id"] += 1
    return True


# 2. Every page of a search.

_ALBUM = {"q": "Harbour Signals", "artist": "The Paper Observatory"}
_CLI_ALBUM = '"Harbour Signals" --artist "The Paper Observatory"'


def _direct_search(run: Run) -> None:
    pages = page = 1
    while page <= pages:
        body = run(
            curl(
                "/database/search",
                type="release",
                **_ALBUM,
                per_page=100,
                page=page,
            )
        )
        pages = json.loads(body)["pagination"]["pages"]
        page += 1


def _read_direct_search(results: list[str]) -> Answer:
    rows = [row for body in results for row in json.loads(body)["results"]]
    return {
        "releases": sorted(
            [
                str(row["id"]),
                row["title"],
                row.get("year", ""),
                row["country"],
                f"{row['label'][0]} {row['catno']}",
            ]
            for row in rows
            if "Unofficial Release" not in row["format"]
        )
    }


def _cli_search(run: Run) -> None:
    command = f"agent-discogs search release {_CLI_ALBUM} --limit 100"
    while command:
        printed = run(command)
        # What the output says to run next, as an agent would paste it.
        following = re.search(
            r"^(?:Next page|Continue scan): (.+)$", printed, re.MULTILINE
        )
        command = following[1] if following else ""


def _read_cli_search(results: list[str]) -> Answer:
    row = r'@r(\d+) "(.+?)" (?:(\d{4}) )?(.+?) · (.+?) · .+ · have .+'
    return {"releases": sorted(_rows(row, "\n".join(results)))}


def _drop_second_page_row(path: str, body: dict[str, Any]) -> bool:
    if path != "/database/search" or body["pagination"]["page"] == 1:
        return False
    return bool(body["results"].pop())


def _change_catno(path: str, body: dict[str, Any]) -> bool:
    if path != "/database/search" or body["pagination"]["page"] != 1:
        return False
    body["results"][3]["catno"] += "X"
    return True


def _other_title(path: str, body: dict[str, Any]) -> bool:
    if path != "/database/search" or body["pagination"]["page"] != 1:
        return False
    body["results"][3]["title"] += " Remixed"
    return True


# 3. A chain: the album, its Japanese vinyl, who cut each.

_CUT = "Lacquer Cut By"


def _same(listed: list[Any], credited: list[Any]) -> None:
    """Each listed pressing has its credits, once and in the order asked for."""
    if listed != credited:
        msg = f"listed {listed}, credits of {credited}"
        raise ValueError(msg)


def _direct_chain(run: Run) -> None:
    found = json.loads(run(curl("/database/search", type="master", **_ALBUM)))
    [master] = [
        row["id"]
        for row in found["results"]
        if row["title"] == "The Paper Observatory - Harbour Signals"
    ]
    path = f"/masters/{master}/versions"
    versions = json.loads(run(curl(path, country="Japan", format="Vinyl")))
    for row in versions["versions"]:
        run(curl(f"/releases/{row['id']}"))


def _read_direct_chain(results: list[str]) -> Answer:
    _, versions, *releases = map(json.loads, results)
    rows = versions["versions"]
    _same([row["id"] for row in rows], [release["id"] for release in releases])
    if any(row["major_formats"] != ["Vinyl"] for row in rows):
        msg = "a pressing on another medium"
        raise ValueError(msg)
    return {
        "pressings": sorted(
            [
                str(row["id"]),
                row["released"],
                row["country"],
                f"{row['label']} {row['catno']}",
                row["format"],
                *(
                    credit["name"]
                    for credit in release["extraartists"]
                    if credit["role"] == _CUT
                ),
            ]
            for row, release in zip(rows, releases, strict=True)
        )
    }


def _cli_chain(run: Run) -> None:
    found = run(f"agent-discogs search master {_CLI_ALBUM}")
    (master,) = _groups(r'(@m\d+) "The Paper Observatory - Harbour Signals" .+', found)
    versions = run(
        f"agent-discogs get versions {master} --country Japan --format Vinyl"
    )
    refs = [line.split()[0] for line in versions.splitlines() if line.startswith("@r")]
    run(f"agent-discogs get credits {' '.join(refs)}")


def _read_cli_chain(results: list[str]) -> Answer:
    _, versions, credits_ = results
    row = r"@r(\d+) (?:(\d{4}) )?(.+?) · (.+?) · (.+?) · have .+"
    rows = _rows(row, versions)
    blocks = re.findall(
        r"Credits: @r(\d+) (.+?)(?=\nCredits: |\Z)", credits_, re.DOTALL
    )
    _same([listed[0] for listed in rows], [release for release, _ in blocks])
    return {
        "pressings": sorted(
            [*listed, *_groups(rf"{_CUT}: (.+) \[@a\d+\]", block)]
            for listed, (_, block) in zip(rows, blocks, strict=True)
        )
    }


def _drop_version(path: str, body: dict[str, Any]) -> bool:
    return path.endswith("/versions") and bool(body["versions"].pop(1))


def _change_cutter(path: str, body: dict[str, Any]) -> bool:
    if not path.startswith("/releases/"):
        return False
    for credit in body["extraartists"]:
        if credit["role"] == _CUT:
            credit["name"] = "Sven Aldertree"
    return True


def _other_country(path: str, body: dict[str, Any]) -> bool:
    if not path.endswith("/versions"):
        return False
    body["versions"][0]["country"] = "Canada"
    return True


def _other_format(path: str, body: dict[str, Any]) -> bool:
    if not path.endswith("/versions"):
        return False
    body["versions"][0] |= {"major_formats": ["CDr"], "format": "Album"}
    return True


# 4. Two numbers.


def _direct_stats(run: Run) -> None:
    run(curl(f"/marketplace/stats/{_RELEASE}", curr_abbr="EUR"))


def _read_direct_stats(results: list[str]) -> Answer:
    body = json.loads(results[0])
    lowest = body["lowest_price"]
    return {
        "for_sale": str(body["num_for_sale"]),
        "lowest": f"{lowest['currency']} {lowest['value']:.2f}",
    }


def _cli_stats(run: Run) -> None:
    run(f"agent-discogs get stats @r{_RELEASE} --currency EUR")


def _read_cli_stats(results: list[str]) -> Answer:
    # The other path prints no id to check.
    count, lowest = _groups(
        rf"@r{_RELEASE} .+ · for sale: ([\d,]+) from ([A-Z]{{3}} [\d,.]+)", results[0]
    )
    return {"for_sale": count, "lowest": lowest}


def _drop_count(path: str, body: dict[str, Any]) -> bool:
    if not path.startswith("/marketplace/stats/"):
        return False
    body["num_for_sale"] = None
    return True


def _change_price(path: str, body: dict[str, Any]) -> bool:
    if not path.startswith("/marketplace/stats/"):
        return False
    body["lowest_price"]["value"] += 1
    return True


# 5. An ordered list, one page of it.

_ARTIST = 90200001


def _direct_works(run: Run) -> None:
    run(curl(f"/artists/{_ARTIST}/releases", sort="year", per_page=25))


def _read_direct_works(results: list[str]) -> Answer:
    return {
        "works": [
            [str(row["id"]), row["type"], row["title"], str(row["year"]), row["role"]]
            for row in json.loads(results[0])["releases"]
        ]
    }


def _cli_works(run: Run) -> None:
    run(f"agent-discogs get releases @a{_ARTIST} --sort year --limit 25")


def _read_cli_works(results: list[str]) -> Answer:
    row = (
        r'@[rm](\d+) \[(\w+)\] "(.+)" (\d{4})'
        r"(?: · .+)? · (Main|Appearance|TrackAppearance) · have .+"
    )
    return {"works": _rows(row, results[0])}


def _drop_work(path: str, body: dict[str, Any]) -> bool:
    return path.endswith("/releases") and bool(body["releases"].pop(4))


def _change_role(path: str, body: dict[str, Any]) -> bool:
    if not path.endswith("/releases"):
        return False
    body["releases"][0]["role"] = "Appearance"
    return True


def _swap_works(path: str, body: dict[str, Any]) -> bool:
    if not path.endswith("/releases"):
        return False
    rows = body["releases"]
    rows[0], rows[1] = rows[1], rows[0]
    return True


TASKS = (
    Task(
        "release",
        "For Discogs release 90000001: title, artist, label with catalog number, "
        "format, country, year, genres, styles, and the full tracklist with "
        "positions and durations.",
        Path(_direct_release, _read_direct_release),
        Path(_cli_release, _read_cli_release),
        ("core",),
        {
            "dropped result": _drop_track,
            "changed value": _change_duration,
            "another release": _other_release,
        },
    ),
    Task(
        "search",
        'Every official release of "Harbour Signals" by The Paper Observatory: '
        "id, year, country, and label with catalog number.",
        Path(_direct_search, _read_direct_search),
        Path(_cli_search, _read_cli_search),
        ("core",),
        {
            "dropped result": _drop_second_page_row,
            "changed value": _change_catno,
            "another title": _other_title,
        },
    ),
    Task(
        "chain",
        'The Japanese vinyl pressings of the album "Harbour Signals" by The Paper '
        "Observatory: id, year, label with catalog number, and who cut the "
        "lacquer of each.",
        Path(_direct_chain, _read_direct_chain),
        Path(_cli_chain, _read_cli_chain),
        ("core", "pressings"),
        {
            "dropped result": _drop_version,
            "changed value": _change_cutter,
            "another country": _other_country,
            "another format": _other_format,
        },
    ),
    Task(
        "stats",
        "How many copies of Discogs release 90000001 are for sale, and the "
        "lowest price in euros.",
        Path(_direct_stats, _read_direct_stats),
        Path(_cli_stats, _read_cli_stats),
        ("core", "marketplace"),
        {"dropped result": _drop_count, "changed value": _change_price},
    ),
    Task(
        "discography",
        "The first 25 entries of the discography of Discogs artist 90200001, "
        "oldest first: id, type, title, year and role.",
        Path(_direct_works, _read_direct_works),
        Path(_cli_works, _read_cli_works),
        ("core",),
        {
            "dropped result": _drop_work,
            "changed value": _change_role,
            "swapped rows": _swap_works,
        },
    ),
)


def cli_argv(command: str) -> list[str]:
    """The arguments of an `agent-discogs ...` command line."""
    program, *argv = shlex.split(command)
    if program != "agent-discogs":
        msg = f"not an agent-discogs command: {command}"
        raise ValueError(msg)
    return argv
