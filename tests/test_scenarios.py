"""The task scenarios of the bundled skills: every Tasks entry's status, the
index of task IDs in `core`, and each working recipe run as written against
a small Discogs world, with the answer it promises and its request count. The
examples of `get <noun> --help` run there too, and the worked examples of the
guides are checked against the CLI's output.

An entry's cost formula is asserted on the world's sizes, so a recipe that
gets cheaper, or a flag it uses that disappears, fails the test named after
its task ID."""

from __future__ import annotations

import json
import random
import re
import shlex
from collections import Counter
from collections.abc import Callable
from pathlib import Path
from typing import Any, NamedTuple

import httpx2
import pytest
from click.testing import CliRunner, Result

from agent_discogs.cli import cli
from agent_discogs.commands.get import NOUN_HELP
from tests.conftest import REPO_ROOT, SKILLS, _FakeAPI, run_doc_filter

_SKILLS_DIR = REPO_ROOT / "src" / "agent_discogs" / "skills"

# The skill each task belongs to.
SKILL_OF = {
    **dict.fromkeys(
        ("A1", "A2", "A3", "A5", "A6", "A7", "E4", "F1", "F2"), "pressings"
    ),
    **dict.fromkeys(
        ("A4", "B1", "B2", "B3", "B4", "B5", "B6", "B7", "B8", "B9", "B10", "B11"),
        "collection",
    ),
    **dict.fromkeys(("B12", "C1", "C2", "C3", "D6", "F5", "G4"), "collection"),
    **dict.fromkeys(
        ("C4", "C5", "C6", "C7", "C8", "D1", "D2", "D3", "D4", "D5", "E1", "E2"),
        "marketplace",
    ),
    **dict.fromkeys(("E3", "E5", "H2"), "marketplace"),
    **dict.fromkeys(("F3", "F4", "G1", "G3", "H1", "I1", "I2", "I3"), "core"),
    **dict.fromkeys(("G2", "G5", "G6", "G7", "G8", "G9", "G10", "G11"), "tracks"),
}
# The tasks nothing can do today; every other task has a recipe test below.
NOT_POSSIBLE = ("B10", "C7", "D3", "E3", "F4", "H1", "H2")
# What the docs write in place of a value the user supplies.
PLACEHOLDERS = {
    "<directory>": "backups",
    "<another pick>": "@r900003",
    "<etching>": "INTD-92346",
    "<folder>": "CDs",
    "<other edition>": "@r900003",
    "<pick>": "@r900005",
    "<seller>": "melomane",
    "<your username>": "me",
}

_HEADING = re.compile(r"^#{1,3} ")
_ENTRY = re.compile(r"^### ([A-Z]\d+) \S")
_STATUS = re.compile(r"^(works, costly|works|not possible)(?: \(([^()]+)\))?$")
# A `#` that starts an issue reference: not a heading, link anchor or code.
_ISSUE = re.compile(r"(?<![\w.#/-])#(\w*)")


class Task(NamedTuple):
    id: str
    skill: str
    location: str
    lines: list[str]

    @property
    def statuses(self) -> list[str]:
        line = next(line for line in self.lines if line.startswith("Status: "))
        return line.removeprefix("Status: ").split("; ")

    @property
    def commands(self) -> list[str]:
        """The `agent-discogs ...` lines of the entry's fenced blocks."""
        found, fenced = [], False
        for line in self.lines:
            if line.startswith("```"):
                fenced = not fenced
            elif fenced and line.startswith("agent-discogs "):
                found.append(line)
        return found


def _tasks() -> list[Task]:
    found = []
    for skill in SKILLS:
        root = _SKILLS_DIR / skill
        for path in [root / "SKILL.md", *sorted(root.glob("references/*.md"))]:
            lines = path.read_text(encoding="utf-8").splitlines()
            starts = [i for i, line in enumerate(lines) if _HEADING.match(line)]
            for start, end in zip(starts, [*starts[1:], len(lines)], strict=True):
                if match := _ENTRY.match(lines[start]):
                    location = f"{path.relative_to(_SKILLS_DIR)}:{start + 1}"
                    found.append(Task(match[1], skill, location, lines[start:end]))
    return found


TASKS = _tasks()
_BY_ID = {task.id: task for task in TASKS}

# Task ID: the statuses its entry gives, one per part. Filled by `recipe`.
STATUSES: dict[str, tuple[str, ...]] = dict.fromkeys(NOT_POSSIBLE, ("not possible",))


def recipe(task_id: str, *statuses: str) -> Callable[[Callable[..., None]], Any]:
    """Mark the test of task `task_id`'s recipe, whose entry gives `statuses`."""

    def mark(test: Callable[..., None]) -> Any:
        assert task_id not in STATUSES, task_id
        STATUSES[task_id] = statuses
        return test

    return mark


# The world. The entries' cost formulas are applied to its sizes.
COLLECTION = 150  # copies in the "All" folder: 2 pages of 100
WANTS = 120  # wants: 2 pages
LABEL_ROWS = 130  # rows of Nothing Records' catalogue: 2 pages
FLOOD_ROWS = 6_500  # rows of Flood's discography: 65 pages, 65 as Producer
NIN_ROWS = 130  # rows of Nine Inch Nails' discography: 2 pages
LISTINGS = 120  # listings of any seller's inventory: 2 pages

TDS = "The Downward Spiral"
_SHARED_BARCODE = "765449234620"
NIN = {"id": 3857, "name": "Nine Inch Nails", "join": ""}
NOTHING = {"id": 647, "name": "Nothing Records", "catno": "INT-92346"}
# The versions of master 3719; 900003 shares 847868's barcode, under another
# catalog number.
VERSIONS = [847868, 352665, *range(900001, 900011)]
VINYL = {352665, 900002, 900004, 900006, 900008, 900010}
# A promo of the master with no date, and an edition with no master, listed a
# year before every version.
UNDATED, UNGROUPED = 900009, 900020
# When a release was added to Discogs, newest first: what a search sorted by
# date lists. The last two are older than I3's cutoff.
ADDED = {
    900005: "2026-11-20T10:00:00-08:00",
    900004: "2026-09-14T10:00:00-07:00",
    900003: "2026-08-02T10:00:00-07:00",
    352665: "2005-01-03T23:17:26-08:00",
    900006: "2004-05-01T10:00:00-07:00",
}
# Copy number: (release id, folder id). Every other copy n is release
# 2000 + n, in Uncategorized (1).
COPIES = {0: (847868, 5), 1: (352665, 5), 140: (847868, 1)}
FOLDERS = [
    {"id": 0, "name": "All", "count": COLLECTION},
    {"id": 1, "name": "Uncategorized", "count": COLLECTION - 2},
    {"id": 5, "name": "CDs", "count": 2},
]
FIELDS = [
    {"id": 1, "name": "Media Condition", "type": "dropdown", "position": 1},
    {"id": 2, "name": "Shelf", "type": "textarea", "position": 2},
]
# Want number: release id. Every other want n is release 4000 + n.
WANTED = {3: 352665, 110: 900003}
# Listing number: release id. Every other listing n is release 6000 + n, so
# listings 20 and 21 are two copies of release 6020.
LISTED = {7: 900003, 21: 6020, 50: 4050, 115: 4100}
GRADES = ["Mint (M)", "Near Mint (NM or M-)", "Very Good Plus (VG+)"]


def pages(items: int) -> int:
    """The API pages of 100 that hold `items`."""
    return -(-items // 100)


def copy_of(n: int) -> int:
    return COPIES.get(n, (2000 + n, 1))[0]


def want_of(n: int) -> int:
    return WANTED.get(n, 4000 + n)


def owned(release_id: int) -> int:
    return sum(copy_of(n) == release_id for n in range(COLLECTION))


def wanted(release_id: int) -> bool:
    return any(want_of(n) == release_id for n in range(WANTS))


def for_sale(release_id: int) -> int:
    return 45 if release_id == 847868 else release_id % 4


def catno_of(release_id: int) -> str:
    """The catalog number on the sleeve of a pressing."""
    return "INTSD-92346" if release_id == 900003 else "INT-92346"


def lowest(release_id: int) -> float:
    return 0.8 if release_id == 847868 else 5.0 + release_id % 40


def _page(items: list[Any], params: dict[str, str], key: str) -> dict[str, Any]:
    page, per = int(params.get("page", 1)), int(params.get("per_page", 50))
    pagination = {
        "page": page,
        "pages": max(1, -(-len(items) // per)),
        "items": len(items),
        "per_page": per,
    }
    return {"pagination": pagination, key: items[(page - 1) * per : page * per]}


def _stats(release_id: int) -> dict[str, Any]:
    return {
        "community": {"in_collection": 900, "in_wantlist": 300},
        "user": {
            "in_collection": owned(release_id),
            "in_wantlist": int(wanted(release_id)),
        },
    }


def _tds(release_id: int) -> dict[str, Any]:
    """The release fields a collection record or a want carries."""
    return {
        "id": release_id,
        "title": TDS,
        "year": 2004 if release_id == 352665 else 1994,
        "artists": [NIN],
        "labels": [{**NOTHING, "catno": catno_of(release_id)}],
        "formats": [{"name": "Vinyl" if release_id in VINYL else "CD"}],
        "genres": ["Electronic", "Rock"],
        "styles": ["Industrial"],
        "master_id": 3719,
    }


def label_of(n: int) -> dict[str, Any]:
    """The label of copy `n`: Nothing Records for The Downward Spiral and
    every third copy, else one of five others."""
    if copy_of(n) in VERSIONS or n % 3 == 0:
        return NOTHING
    return {"id": 700 + n % 5, "name": f"Label {n % 5}"}


def artist_of(n: int) -> dict[str, Any]:
    return (
        NIN if copy_of(n) in VERSIONS else {"id": 5000 + n % 40, "name": f"A{n % 40}"}
    )


def year_of(n: int) -> int:
    return _tds(copy_of(n))["year"] if copy_of(n) in VERSIONS else 1960 + n % 40


def jazz(n: int) -> bool:
    return copy_of(n) not in VERSIONS and n % 10 == 5


def cd(n: int) -> bool:
    """Whether copy `n` is one of the Jazz CDs, which `--format Vinyl` drops."""
    return jazz(n) and n % 20 == 15


def _record(n: int) -> dict[str, Any]:
    """Copy `n`: one of the three Downward Spiral copies, else an LP by one
    of 40 artists, Jazz when n % 10 == 5 (a CD when n % 20 == 15), one year a
    copy from 1960."""
    release_id, folder = COPIES.get(n, (2000 + n, 1))
    info = (
        _tds(release_id)
        if release_id in VERSIONS
        else {
            "id": release_id,
            "title": f"Record {n}",
            "year": year_of(n),
            "artists": [{**artist_of(n), "join": ""}],
            "labels": [{**label_of(n), "catno": f"CAT{n}"}],
            "formats": [
                {"name": "CD"} if cd(n) else {"name": "Vinyl", "descriptions": ["LP"]}
            ],
            "genres": ["Jazz"] if jazz(n) else ["Electronic"],
            "styles": ["Hard Bop"] if jazz(n) else ["House"],
        }
    )
    record: dict[str, Any] = {
        "id": release_id,
        "instance_id": 10_000 + n,
        "folder_id": folder,
        "rating": 0,
        "date_added": f"2026-{n % 9 + 1:02d}-01T10:00:00-07:00",
        "basic_information": info,
    }
    if n == 0:
        record["notes"] = [
            {"field_id": 1, "value": "Very Good Plus (VG+)"},
            {"field_id": 2, "value": "A3"},
        ]
    if n == 1:  # a grade with no price suggestion
        record["notes"] = [{"field_id": 1, "value": "Very Good (VG)"}]
    return record


def _want(n: int) -> dict[str, Any]:
    release_id = want_of(n)
    if release_id in VERSIONS:
        return {"id": release_id, "basic_information": _tds(release_id)}
    info = {
        "id": release_id,
        "title": f"Wanted {n}",
        "year": 1980,
        "artists": [{"id": 6000, "name": "Wanted Artist", "join": ""}],
        "genres": ["Jazz"],
    }
    return {"id": release_id, "basic_information": info}


def _title(i: int) -> str:
    """Track `i` of The Downward Spiral, which ends with `Hurt`."""
    return "Hurt" if i == 14 else f"Track {i}"


def _release(release_id: int) -> dict[str, Any]:
    """`/releases/{id}`: a pressing of The Downward Spiral in full, any other
    release bare."""
    if release_id == UNGROUPED:
        return {"id": release_id, "title": TDS, "year": 1993, "country": "US"}
    if release_id not in VERSIONS:
        return {"id": release_id, "title": f"Release {release_id}", "year": 1990}
    vinyl = release_id in VINYL
    undated = {"year": 0} if release_id == UNDATED else {}
    descriptions = ["Album", "Promo"] if undated else ["Album"]
    return {
        **_tds(release_id),
        **undated,
        "country": "US",
        "formats": [
            {"name": "Vinyl", "qty": "2", "descriptions": ["LP", "Album"]}
            if vinyl
            else {"name": "CD", "qty": "1", "descriptions": descriptions}
        ],
        "notes": "Mastered at Future Disc.",
        "identifiers": [
            {"type": "Barcode", "value": _SHARED_BARCODE},
            {"type": "Matrix / Runout", "value": f"INTD-92346 {release_id} TB"},
        ],
        "extraartists": [
            {"id": 20661, "name": "Flood", "role": "Producer"},
            {"id": 31, "name": "Tom Baker (2)", "role": "Mastered By"},
        ],
        "tracklist": [
            {"position": str(i), "title": _title(i), "duration": "4:39"}
            for i in range(1, 15)
        ],
        "community": {"have": 7618, "want": 1355},
        "companies": [
            {
                "id": 265644,
                "name": "Future Disc",
                "catno": "",
                "entity_type_name": "Mastered At",
            }
        ],
        "images": [{"type": "primary", "uri": f"https://img/{release_id}.jpg"}],
        "date_added": ADDED.get(release_id),
    }


def _search(params: dict[str, str]) -> dict[str, Any]:
    if params.get("type") == "artist":
        rows = [
            {"id": artist["id"], "type": "artist", "title": artist["name"]}
            for artist in ARTISTS.values()
            if all(
                any(
                    _words(params.get(key, "")) <= _words(name)
                    for name in (artist["name"], *artist["namevariations"])
                )
                for key in ("q", "anv")
            )
        ]
        return _page(rows, params, "results")
    if {"track", "credit", "format"} & params.keys():
        return _track_search(params)
    if params.get("type") == "master":
        rows = [{"id": 3719, "type": "master", "title": f"Nine Inch Nails - {TDS}"}]
        return _page(rows, params, "results")
    ids = [847868, 900003] if "barcode" in params else [847868, 352665, UNGROUPED]
    if "catno" in params:
        ids = [847868]
    if params.get("sort") == "date_added":
        ids = list(ADDED)
    rows = [
        {
            "id": i,
            "type": "release",
            "title": f"Nine Inch Nails - {TDS}",
            "year": "1993" if i == UNGROUPED else "1994",
            "country": "US",
            "label": ["Nothing Records"],
            "catno": catno_of(i),
            "format": ["Vinyl", "LP"] if i in VINYL else ["CD", "Album"],
            "master_id": 0 if i == UNGROUPED else 3719,
            "community": {"have": 7618, "want": 1355},
        }
        for i in ids
    ]
    return _page(rows, params, "results")


def _version(release_id: int) -> dict[str, Any]:
    released = {352665: "2004", UNDATED: ""}
    return {
        "id": release_id,
        "title": TDS,
        "released": released.get(release_id, "1994"),
        "country": "US",
        "label": "Nothing Records",
        "catno": catno_of(release_id),
        "format": "Vinyl, LP, Album"
        if release_id in VINYL
        else "CD, Album, Promo"
        if release_id == UNDATED
        else "CD, Album",
        "stats": _stats(release_id),
    }


def _listing(n: int) -> dict[str, Any]:
    release_id = LISTED.get(n, 6000 + n)
    return {
        "id": 70_000 + n,
        "status": "For Sale",
        "condition": GRADES[n % 3],
        "sleeve_condition": GRADES[n % 3],
        "price": {"value": 20.0 + n % 30, "currency": "EUR"},
        "ships_from": "France",
        "posted": "2026-03-01T10:00:00-07:00",
        "release": {
            "id": release_id,
            "artist": "Artist",
            "title": f"Album {n}",
            "format": "LP, Album",
            "thumbnail": f"https://img/{release_id}-150.jpg",
        },
    }


def _flood(i: int) -> dict[str, Any]:
    role = "Producer" if i % 100 == 7 else "Mixed By"
    return {"id": 8000 + i, "type": "release", "title": f"Work {i}", "role": role}


def _catalogue(release_id: int) -> dict[str, Any]:
    return {
        "id": release_id,
        "title": TDS if release_id in VERSIONS else f"Catalogue {release_id}",
        "artist": "Nine Inch Nails",
        "catno": f"NOTHING {release_id}",
        "year": _tds(release_id)["year"]
        if release_id in VERSIONS
        else 1970 + release_id % 40,
        "stats": _stats(release_id),
    }


# The releases the tracks recipes read, whose tracklists and credits differ
# where the recipes look: a bonus track on one edition, a part of a suite,
# artists with similar names, and remixes by and of Nine Inch Nails.
def _track(position: str, title: str, duration: str = "", **more: Any) -> Any:
    kind = {"position": position, "title": title, "duration": duration}
    return {"type_": "track", **kind, **more}


def _by(artist_id: int, name: str, role: str = "", tracks: str = "") -> dict[str, Any]:
    return {"id": artist_id, "name": name, "role": role, "tracks": tracks}


def _album(start: int, end: int, shift: int = 0, disc: str = "") -> list[Any]:
    """Tracks `start` to `end` of 847868, `shift` positions later."""
    return [
        _track(f"{disc}{i + shift}", _title(i), "4:39") for i in range(start, end + 1)
    ]


def _tracks_release(
    release_id: int, master_id: int, title: str, artist: Any, fmt: str, **more: Any
) -> dict[str, Any]:
    return {
        "id": release_id,
        "master_id": master_id,
        "title": title,
        "year": 1994,
        "country": "US",
        "artists": [artist],
        "formats": [{"name": "CD", "qty": "1", "descriptions": [fmt]}],
        **more,
    }


TRACK_RELEASES = {
    release["id"]: release
    for release in (
        _tracks_release(
            4672193,
            3719,
            TDS,
            NIN,
            "Album",
            country="Japan",
            tracklist=[
                *_album(1, 9),
                _track("10", "Dead Souls [Bonus Track]", "4:50"),
                *_album(10, 14, shift=1),
            ],
        ),
        _tracks_release(
            865067,
            3719,
            TDS,
            NIN,
            "Album",
            country="Europe",
            year=2005,
            tracklist=[
                *_album(1, 13, disc="1-"),
                _track("1-14", "Hurt", "6:13"),
                {**_track("", "Remixes And B-Sides"), "type_": "heading"},
                _track("2-5", "Dead Souls", "4:53"),
                _track("2-6", "Hurt (Quiet)", "5:08"),
                _track("2-9", "Memorabilia", "7:22"),
            ],
        ),
        _tracks_release(
            4403,
            52597,
            "Closer To God",
            NIN,
            "Maxi-Single",
            tracklist=[
                _track("1", "Closer To God", "5:05"),
                _track(
                    "2",
                    "Closer (Precursor)",
                    "7:16",
                    extraartists=[
                        _by(660, "Coil", "Remix"),
                        _by(62067, "Danny Hyde", "Remix"),
                    ],
                ),
                _track(
                    "5",
                    "Memorabilia",
                    extraartists=[_by(661, "Coil (2)", "Performer")],
                ),
                _track("9", "Closer", "6:26"),
            ],
            extraartists=[
                _by(27457, "Trent Reznor", "Remix", "1"),
                _by(20661, "Flood", "Performer", "9"),
            ],
            notes="Exact credit roles are unspecified.",
        ),
        _tracks_release(
            805767,
            3755,
            "Further Down The Spiral",
            NIN,
            "Album",
            tracklist=[
                _track("5", "Hurt (Quiet)", "5:08"),
                {
                    **_track("", "The Beauty Of Being Numb", "5:06"),
                    "type_": "index",
                    "sub_tracks": [
                        _track("10a", "Section A", "1:41"),
                        _track("10b", "Section B", "3:25"),
                    ],
                },
            ],
        ),
        _tracks_release(
            97226,
            53966,
            "I'm Afraid Of Americans",
            _by(10263, "David Bowie"),
            "Maxi-Single",
            tracklist=[
                _track(str(i), f"I'm Afraid Of Americans (V{i})") for i in range(1, 7)
            ],
            extraartists=[
                _by(3857, "Nine Inch Nails", "Remix [Reproduced By]", "1 to 4, 6"),
                _by(417, "Photek", "Remix", "5"),
            ],
        ),
        _tracks_release(
            801435,
            61278,
            "The Crow",
            _by(194, "Various"),
            "Album",
            tracklist=[
                _track("1", "Burn", "6:39", artists=[_by(28972, "The Cure")]),
                _track("4", "Dead Souls", "4:52", artists=[NIN]),
            ],
        ),
        _tracks_release(
            1156598,
            498,
            "Lizard",
            _by(70828, "King Crimson"),
            "Album",
            tracklist=[
                _track(
                    "A1",
                    "Cirkus",
                    "6:28",
                    extraartists=[_by(5084, "Jon Anderson (2)", "Technician")],
                ),
                {
                    **_track("", "Lizard", "22:24"),
                    "type_": "index",
                    "sub_tracks": [
                        _track(
                            "Ba",
                            "Prince Rupert Awakes",
                            "4:34",
                            extraartists=[_by(5083, "Jon Anderson", "Vocals")],
                        ),
                        _track("Bc1", "Dawn Song"),
                    ],
                },
            ],
            extraartists=[_by(253141, "Gordon Haskell", "Vocals")],
        ),
        _tracks_release(
            6393828,
            13442,
            "Under Pressure",
            _by(81013, "Queen"),
            "Single",
            artists=[
                {**_by(81013, "Queen"), "join": "&"},
                _by(10263, "David Bowie"),
            ],
            tracklist=[_track("A", "Under Pressure"), _track("B", "Soul Brother")],
            extraartists=[_by(0, "Queen/Bowie", "Written By", "A")],
        ),
        _tracks_release(
            6395224,
            1078489,
            "You've Got A Habit Of Leaving",
            {**_by(1240431, "David Robert Jones"), "anv": "Davy Jones"},
            "Single",
            tracklist=[_track("A", "You've Got A Habit Of Leaving")],
        ),
    )
}
# Two aliases of one person. Contributors filed one text under both refs: as
# the name of the second and as a variation of the first.
ARTISTS: dict[int, dict[str, Any]] = {
    10263: {
        "id": 10263,
        "name": "David Bowie",
        "namevariations": ["Bowie", "David Robert Jones"],
        "aliases": [{"id": 1240431, "name": "David Robert Jones"}],
    },
    1240431: {
        "id": 1240431,
        "name": "David Robert Jones",
        "namevariations": ["Davy Jones"],
        "aliases": [{"id": 10263, "name": "David Bowie"}],
    },
}
# The masters of those releases but 3719, by id: the first release is the main.
TRACK_MASTERS = {
    release["master_id"]: release
    for release in reversed(TRACK_RELEASES.values())
    if release["master_id"] != 3719
}


def _words(text: str) -> set[str]:
    return set(re.findall(r"\w+", text.casefold()))


def _all_tracks(tracklist: list[Any]) -> list[Any]:
    """The tracks of `tracklist`, parts of a suite included."""
    return [t for top in tracklist for t in (top, *top.get("sub_tracks", []))]


def _found(release: dict[str, Any], params: dict[str, str]) -> bool:
    """Whether a search returns `release`, as Discogs was seen to match: words
    of one track title for `track`, the release's own artists for `artist`,
    and for `credit` its credits and its tracks' artists and credits."""
    tracks = _all_tracks(release["tracklist"])
    credited = release.get("extraartists", []) + [
        artist
        for track in tracks
        for artist in track.get("artists", []) + track.get("extraartists", [])
    ]
    fields = {
        "artist": [a["name"] for a in release["artists"]],
        "credit": [c["name"] for c in credited],
        "format": release["formats"][0]["descriptions"],
        "release_title": [release["title"]],
        "track": [t["title"] for t in tracks],
    }
    return all(
        any(_words(params[name]) <= _words(value) for value in values)
        for name, values in fields.items()
        if name in params
    )


def _track_search(params: dict[str, str]) -> dict[str, Any]:
    rows = {}
    for release in (_release(847868), *TRACK_RELEASES.values()):
        if not _found(release, params):
            continue
        kind = params["type"]
        row_id = release["id" if kind == "release" else "master_id"]
        rows[row_id] = {
            "id": row_id,
            "type": kind,
            "title": f"{release['artists'][0]['name']} - {release['title']}",
            "country": release["country"],
            "format": ["CD", *release["formats"][0]["descriptions"]],
            "master_id": release["master_id"],
        }
    return _page(list(rows.values()), params, "results")


def _edition(release: dict[str, Any]) -> dict[str, Any]:
    """The versions row of a release of `TRACK_RELEASES`."""
    return {
        "id": release["id"],
        "title": release["title"],
        "released": str(release["year"]),
        "country": release["country"],
        "format": ", ".join(release["formats"][0]["descriptions"]),
    }


def _nin_row(i: int) -> dict[str, Any]:
    """Row `i` of Nine Inch Nails' discography: a remix, an appearance on a
    track, an appearance, else a release of their own."""
    named = {
        20: (53966, "Remix"),
        40: (52597, "Main"),
        60: (61278, "TrackAppearance"),
        110: (9110, "Appearance"),
    }
    row_id, role = named.get(i, (9200 + i, "Main"))
    title = TRACK_MASTERS[row_id]["title"] if row_id in TRACK_MASTERS else f"Work {i}"
    kind = "master" if row_id in TRACK_MASTERS else "release"
    return {"id": row_id, "type": kind, "title": title, "role": role}


_ME = "/users/me"
_FOLDER = re.compile(rf"{_ME}/collection/folders/(\d+)/releases")
# Release 847868 has a second row, on the last page, with another catalog
# number, and 3003 has the number of 3002.
_CATALOGUE = [847868, 352665, *range(3002, 3000 + LABEL_ROWS - 1), 847868]
_CATNOS = {1: "INT-92346", LABEL_ROWS: "INTV-92346", 4: "NOTHING 3002"}
_VALUE = {"minimum": "€310.00", "median": "€455.50", "maximum": "€1,020.00"}


def _account(path: str, params: dict[str, str]) -> object:
    """The token's user `me`: profile, collection and wantlist."""
    if path == "/oauth/identity":
        return {"id": 7, "username": "me"}
    if path == _ME:
        return {"id": 7, "username": "me", "curr_abbr": "EUR"}
    if path == f"{_ME}/collection/folders":
        return {"folders": FOLDERS}
    if path == f"{_ME}/collection/fields":
        return {"fields": FIELDS}
    if path == f"{_ME}/collection/value":
        return _VALUE
    if path == f"{_ME}/lists":
        return _page([{"id": 123, "name": "Pressings"}], params, "lists")
    if path == f"{_ME}/wants":
        return _page([_want(n) for n in range(WANTS)], params, "wants")
    records = [_record(n) for n in range(COLLECTION)]
    if path.startswith(f"{_ME}/collection/releases/"):
        release_id = int(path.rpartition("/")[2])
        return _page([r for r in records if r["id"] == release_id], params, "releases")
    folder = _FOLDER.fullmatch(path)
    assert folder, path
    if folder_id := int(folder[1]):
        records = [r for r in records if r["folder_id"] == folder_id]
    return _page(records, params, "releases")


def world(path: str, params: dict[str, str]) -> object:
    """Discogs as `me` sees it: their account, The Downward Spiral's master
    3719 and its pressings, the discographies of Flood and Nine Inch Nails,
    the masters and releases of `TRACK_RELEASES`, Nothing Records' catalogue,
    and any seller's inventory, theirs included."""
    if path.endswith("/inventory"):
        return _page([_listing(n) for n in range(LISTINGS)], params, "listings")
    if path == "/oauth/identity" or path.startswith(_ME + "/") or path == _ME:
        return _account(path, params)
    if path == "/database/search":
        return _search(params)
    if path == "/masters/3719":
        return {
            "id": 3719,
            "title": TDS,
            "year": 1994,
            "artists": [NIN],
            "main_release": 847868,
            "tracklist": _release(847868)["tracklist"],
        }
    if path == "/masters/3719/versions":
        rows = [_version(i) for i in VERSIONS]
        if {"country", "released"} & params.keys():
            rows += [
                _edition(r) for r in TRACK_RELEASES.values() if r["master_id"] == 3719
            ]
            rows = [
                r
                for r in rows
                if params.get("country", r["country"]) == r["country"]
                and params.get("released", r["released"]) == r["released"]
            ]
        if "format" in params:
            rows = [r for r in rows if params["format"] in r["format"].split(", ")]
        return _page(rows, params, "versions")
    if path == "/artists/20661":
        return {"id": 20661, "name": "Flood"}
    if path == "/artists/20661/releases":
        return _page([_flood(i) for i in range(FLOOD_ROWS)], params, "releases")
    if artist := re.fullmatch(r"/artists/(10263|1240431)", path):
        return ARTISTS[int(artist[1])]
    if path == "/artists/3857":
        return {"id": 3857, "name": "Nine Inch Nails"}
    if path == "/artists/3857/releases":
        return _page([_nin_row(i) for i in range(NIN_ROWS)], params, "releases")
    if path == "/lists/123":
        items = [{"id": 847868, "type": "release", "display_title": TDS}]
        return {"id": 123, "name": "Pressings", "items": items}
    if path == "/labels/647":
        return {"id": 647, "name": "Nothing Records"}
    if path == "/labels/647/releases":
        rows = [
            {**_catalogue(i), "catno": _CATNOS.get(n, f"NOTHING {i}")}
            for n, i in enumerate(_CATALOGUE, 1)
        ]
        return _page(rows, params, "releases")
    if master := re.fullmatch(r"/masters/(\d+)(/versions)?", path):
        main = TRACK_MASTERS[int(master[1])]
        if master[2]:
            return _page([_edition(main)], params, "versions")
        return {**main, "id": int(master[1]), "main_release": main["id"]}
    kind, _, number = path.rpartition("/")
    release_id = int(number)
    if kind == "/releases":
        return TRACK_RELEASES.get(release_id) or _release(release_id)
    if kind == "/marketplace/stats":
        currency = params.get("curr_abbr", "EUR")
        price = {"value": lowest(release_id), "currency": currency}
        return {
            "num_for_sale": for_sale(release_id) or None,
            "lowest_price": price if for_sale(release_id) else None,
            "blocked_from_sale": False,
        }
    assert kind == "/marketplace/price_suggestions", path
    values = (40.0, 32.0, 24.5)
    pairs = zip(GRADES, values, strict=True)
    return {grade: {"currency": "EUR", "value": value} for grade, value in pairs}


Sent = list[tuple[str, dict[str, str]]]


class Run(NamedTuple):
    stdout: str
    sent: Sent

    def row(self, ref: str) -> str:
        """The output line that starts with `ref`."""
        return next(line for line in self.stdout.splitlines() if line.startswith(ref))

    def refs(self) -> list[str]:
        """The ref starting each row, in order."""
        return [
            line.split()[0] for line in self.stdout.splitlines() if line[:2] == "@r"
        ]

    def fitting(self, clue: str) -> list[str]:
        """The refs of the `get release -c -v` entries that carry `clue`, a
        text seen on the copy."""
        entries = re.split(r"^(?=@r\d+ \[release\])", self.stdout, flags=re.MULTILINE)
        return [entry.split()[0] for entry in entries if clue in entry]

    def matching(self, clue: str) -> list[str]:
        """`fitting`, for the documents of several refs under `--json`."""
        return [
            entry["ref"]
            for entry in self.json()
            if clue in json.dumps(entry, ensure_ascii=False)
        ]

    def json(self) -> Any:
        return json.loads(self.stdout)

    def continuation(self) -> list[str]:
        """The argv of the printed `Next page:` or `Continue scan:`."""
        line = next(
            line
            for line in self.stdout.splitlines()
            if line.startswith(("Next page:", "Continue scan:"))
        )
        return shlex.split(line.split(":", 1)[1])[1:]


class World:
    """The real SDK client, with a token and an in-memory cache, over
    `world`, or another `answer`; `cold()` starts again with an empty cache."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        answer: Callable[[str, dict[str, str]], object] = world,
    ) -> None:
        self._monkeypatch = monkeypatch
        self._answer = answer
        monkeypatch.setenv("DISCOGS_TOKEN", "test-token")
        self.cold()

    def cold(self) -> None:
        self._api = _FakeAPI(self._monkeypatch, self._answer)

    def run(self, argv: list[str], *, exit_code: int = 0) -> Run:
        start = len(self._api.sends)
        result = CliRunner().invoke(cli, argv)
        assert result.exit_code == exit_code, result.output
        return Run(result.stdout, list(self._api.sends[start:]))

    def cached(self, argv: list[str]) -> tuple[Result, Sent]:
        """`argv` under `--cached`, which may fail, and what it sent."""
        start = len(self._api.sends)
        result = CliRunner().invoke(cli, ["--cached", *argv])
        return result, list(self._api.sends[start:])


@pytest.fixture
def discogs(monkeypatch: pytest.MonkeyPatch) -> World:
    return World(monkeypatch)


def commands(task_id: str) -> list[list[str]]:
    """The argv of each command of the task's entry, its placeholders filled."""
    found = []
    for line in _BY_ID[task_id].commands:
        for placeholder, value in PLACEHOLDERS.items():
            line = line.replace(placeholder, value)  # noqa: PLW2901
        found.append(shlex.split(line)[1:])
    return found


def page(argv: list[str], number: int) -> list[str]:
    return [*argv, "--page", str(number)]


def paths(sent: Sent) -> list[str]:
    return [path for path, _ in sent]


# The unofficial releases of the pressings guide: a tagged release, a promo
# tagged in part, one with both tags, and a concert recording nobody tagged, all
# in one master.
_TAGGED, _PARTIAL, _BOTH, _UNTAGGED = 990001, 990002, 990003, 990004
_TAGS = {
    _TAGGED: ["CD", "Album", "Unofficial Release"],
    _PARTIAL: ["CD", "Album", "Promo", "Partially Unofficial"],
    _BOTH: ["CD", "Album", "Partially Unofficial", "Unofficial Release"],
    _UNTAGGED: ["CD", "Album"],
}


def _unofficial_world(path: str, params: dict[str, str]) -> object:
    """`world`, whose search, versions and collection hold the releases of
    `_TAGS`. As at Discogs, `format` keeps a whole description."""
    kept = [i for i, tags in _TAGS.items() if params.get("format", "CD") in tags]
    common = {"title": TDS, "country": "US"}
    if path == "/database/search":
        rows = [
            {"id": i, "type": "release", "format": _TAGS[i], "master_id": 3719}
            for i in kept
        ]
        return _page([{**common, **row} for row in rows], params, "results")
    if path == "/masters/3719/versions":
        rows = [{"id": i, "format": ", ".join(_TAGS[i])} for i in kept]
        return _page([{**common, **row} for row in rows], params, "versions")
    if _FOLDER.fullmatch(path):
        records = [
            {
                "id": i,
                "instance_id": i,
                "folder_id": 1,
                "basic_information": {
                    "id": i,
                    "title": TDS,
                    "artists": [NIN],
                    "formats": [{"name": name, "descriptions": descriptions}],
                },
            }
            for i, (name, *descriptions) in _TAGS.items()
        ]
        return _page(records, params, "releases")
    return world(path, params)


@pytest.mark.parametrize(
    ("argv", "default"),
    [
        (["search", "release", TDS], "official"),
        (["get", "versions", "@m3719"], "all"),
        (["get", "collection"], "all"),
    ],
)
def test_official_means_untagged_not_authorized(
    monkeypatch: pytest.MonkeyPatch, argv: list[str], default: str
) -> None:
    discogs = World(monkeypatch, _unofficial_world)
    kept = {
        "official": [f"@r{_PARTIAL}", f"@r{_UNTAGGED}"],
        "unofficial": [f"@r{_TAGGED}", f"@r{_BOTH}"],
        "all": [f"@r{i}" for i in _TAGS],
    }
    assert discogs.run(argv).refs() == kept[default]
    for release_type, refs in kept.items():
        discogs.cold()
        run = discogs.run([*argv, "--release-type", release_type])
        assert run.refs() == refs
        asked = {params["format"] for _, params in run.sent if "format" in params}
        by_discogs = release_type == "unofficial" and argv[-1] != "collection"
        assert asked == ({"Unofficial Release"} if by_discogs else set())
    # The guide's way to list all that have the partial tag.
    if argv[0] == "search":
        partly = ["--release-type", "all", "--format", "Partially Unofficial"]
        assert discogs.run([*argv, *partly]).refs() == [f"@r{_PARTIAL}", f"@r{_BOTH}"]


def test_an_unfinished_scan_cannot_rule_out_an_untagged_version(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The versions check of the pressings guide, on a master whose only
    untagged version is on the second page."""
    text = (_SKILLS_DIR / "pressings/references/discogs-domain.md").read_text("utf-8")
    (check,) = re.findall(
        r"`(get versions @m\.\.\. --release-type official .+?)`", text
    )
    argv = shlex.split(check.replace("@m...", "@m3719"))
    tags = dict.fromkeys(range(991000, 991100), _TAGS[_TAGGED])
    tags |= {991050: _TAGS[_PARTIAL], _UNTAGGED: _TAGS[_UNTAGGED]}
    monkeypatch.setattr(f"{__name__}._TAGS", tags)
    discogs = World(monkeypatch, _unofficial_world)
    stopped = discogs.run([*argv, "--max-requests", "1"]).json()
    (partial,) = stopped["results"]
    assert partial["ref"] == "@r991050"
    assert "Partially Unofficial" in partial["format"]
    assert stopped["pagination"]["capped"] is True
    assert stopped["pagination"]["stop_reason"] == "max_requests"
    cursor = stopped["pagination"]["next_cursor"]
    assert cursor is not None  # not "none in this master"
    rest = discogs.run([*argv, "--after", cursor]).json()
    assert [row["ref"] for row in rest["results"]] == [f"@r{_UNTAGGED}"]
    assert rest["pagination"]["next_cursor"] is None


# The help of a noun.


@pytest.mark.parametrize(
    "example", [example for about in NOUN_HELP.values() for example in about.examples]
)
def test_each_example_of_a_nouns_help_works(discogs: World, example: str) -> None:
    program, *argv = shlex.split(example)
    assert program == "agent-discogs"
    run = discogs.run(argv)
    assert run.sent
    assert run.stdout
    discogs.cold()  # so what the first run cached cannot help this one
    output = discogs.run([*argv, "--json"]).json()
    # Several refs print a list of documents. Only a listing has `results`, and
    # only --count-by has `counts`: neither may be empty.
    for document in output if isinstance(output, list) else [output]:
        assert document.get("results", True)
        assert document.get("counts", True)


def test_the_label_example_keeps_only_its_year(discogs: World) -> None:
    (example,) = (e for e in NOUN_HELP["releases"].examples if "--year" in e)
    run = discogs.run(shlex.split(example)[1:])
    kept = [i for i in _CATALOGUE if _catalogue(i)["year"] == 1994]
    assert len(kept) == 5  # 847868 on both its rows
    assert run.refs() == [f"@r{i}" for i in kept]


# The worked examples of the guides: the cassette the tracks reference counts.


def _side(side: str) -> list[Any]:
    medley = [_track(f"{side}1a", "Song One"), _track(f"{side}1b", "Song Two")]
    return [
        {**_track("", "Recorded In Concert"), "type_": "heading"},
        {**_track("", "Medley", "8:00"), "type_": "index", "sub_tracks": medley},
        _track(f"{side}2.1", "Song Three", "4:00"),
        _track(f"{side}2.2", "(silence)", "1:00"),
        _track(f"{side}2.3", "Song Four", "3:00"),
        _track(f"{side}3", "Song Five", "5:00"),
    ]


def test_the_cassette_of_the_tracks_reference_prints_as_written(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    reference = _SKILLS_DIR / "tracks" / "references" / "track-research.md"
    section = reference.read_text(encoding="utf-8")
    section = section.split("\n## Songs, Tracks and Appearances\n", 1)[1]
    section = section.split("\n## ", 1)[0]
    (side_a,) = re.findall(r"^```\n(.*?)^```$", section, re.MULTILINE | re.DOTALL)
    (summary,) = re.findall(r"`(Tracks: [^`]+)`", section)
    cassette = {
        "id": 1,
        "title": "Cassette",
        "formats": [{"name": "Cassette", "qty": "1"}],
        "notes": "Same tracks on both sides.",
        "tracklist": [*_side("A"), *_side("B")],
    }
    api = _FakeAPI(monkeypatch, lambda _path, _params: cassette)
    outputs = []
    for argv in (["tracks", "1"], ["get", "release", "1", "-v"]):
        result = CliRunner().invoke(cli, argv)
        assert result.exit_code == 0, result.output
        outputs.append(result.stdout)
    tracks, notes = outputs
    assert side_a + side_a.replace(" A", " B") in tracks
    assert "Notes: Same tracks on both sides." in notes
    compact = CliRunner().invoke(cli, ["get", "release", "1", "-c"])
    assert summary in compact.stdout.splitlines()
    # The notes and the summary are in the response `tracks` read.
    assert len(api.sends) == 1


# The entries.


def test_each_task_has_one_entry_in_its_skill() -> None:
    entries = Counter(task.id for task in TASKS)
    assert {i: n for i, n in entries.items() if n != 1} == {}
    assert {task.id: task.skill for task in TASKS} == SKILL_OF


def test_core_indexes_each_task_under_its_skill() -> None:
    text = (_SKILLS_DIR / "core" / "SKILL.md").read_text(encoding="utf-8")
    section = text.split("\n## Tasks\n", 1)[1].split("\n## ", 1)[0]
    index = {}
    for line in section.splitlines():
        if match := re.fullmatch(r"- (\w+)\b.*: ([A-Z]\d+(?:, [A-Z]\d+)*)", line):
            for task_id in match[2].split(", "):
                assert task_id not in index, f"{task_id} indexed twice"
                index[task_id] = match[1]
    assert index == SKILL_OF


@pytest.mark.parametrize("task", TASKS, ids=[t.id for t in TASKS])
def test_entry_states_its_status_and_what_would_change_it(task: Task) -> None:
    parts = [_STATUS.fullmatch(part) for part in task.statuses]
    assert all(parts), f"{task.location}: {task.statuses}"
    kinds = tuple(part[1] for part in parts if part)
    assert kinds == STATUSES[task.id], task.location
    if len(kinds) > 1:  # each part names what it covers
        assert all(part and part[2] for part in parts), task.location
    if {"works, costly", "not possible"} & set(kinds):
        assert any(line.startswith("Would need: ") for line in task.lines)
    if "not possible" in kinds:
        assert any(line.startswith("Why not") for line in task.lines)
    # A working part shows its commands and their cost; nothing else does.
    assert bool(task.commands) == any(k.startswith("works") for k in kinds)
    assert any(line.startswith("Cost: ") for line in task.lines) == bool(task.commands)


@pytest.mark.parametrize("task", TASKS, ids=[t.id for t in TASKS])
def test_entry_cites_issues_by_number(task: Task) -> None:
    for line in task.lines[1:]:
        for reference in _ISSUE.findall(line):
            assert re.fullmatch(r"\d+", reference), f"{task.location}: #{reference}"


def test_every_task_has_a_status() -> None:
    assert set(STATUSES) == set(SKILL_OF)


# The recipes, as the entries write them. pressings:


@recipe("A1", "works")
def test_a1_barcode_with_ownership_and_wants(discogs: World) -> None:
    search, *_ = commands("A1")
    run = discogs.run(search)
    assert len(run.sent) == 1 + 1 + pages(COLLECTION) + pages(WANTS)
    assert run.row("@r847868").endswith("→ @m3719 · owned ×2 · not wanted")  # noqa: RUF001
    assert run.row("@r900003").endswith("→ @m3719 · not owned · wanted")


@pytest.mark.parametrize("copies", [0, 1])
def test_a1_partial_read_leaves_an_edition_undecided(
    discogs: World, monkeypatch: pytest.MonkeyPatch, copies: int
) -> None:
    """The cap reads 1 of the 2 collection pages. `owned ?` is the same whether
    page 2 holds a copy of 900003 or not; only the later reads tell."""
    if copies:
        monkeypatch.setitem(COPIES, 120, (900003, 1))
    _, capped, check = commands("A1")
    run = discogs.run(capped)  # exit 0
    assert len(run.sent) == 3
    assert "stopped at --max-requests 3 (100 of 150 records read)" in run.stdout
    assert run.row("@r847868").endswith("· owned")  # the copy on page 2 is missing
    assert run.row("@r900003").endswith("· owned ?")

    answer = "owned: Uncategorized" if copies else "not owned"
    run = discogs.run(check)
    assert len(run.sent) == 2 + 1  # 1 per edition, the folder list
    assert run.row("@r847868") == "@r847868 owned ×2: CDs, Uncategorized"  # noqa: RUF001
    assert run.row("@r900003") == f"@r900003 {answer}"

    run = discogs.run(capped)  # reads on past the cached page
    assert len(run.sent) == pages(COLLECTION) - 1
    assert run.row("@r847868").endswith("· owned ×2")  # noqa: RUF001
    assert run.row("@r900003").endswith("· owned" if copies else "· not owned")


@recipe("A2", "works, costly")
def test_a2_runout_then_identifiers(discogs: World) -> None:
    search, identifiers = commands("A2")
    run = discogs.run(search)
    assert run.sent[0][1]["barcode"] == "INTD-92346"
    assert len(run.sent) == 1
    run = discogs.run(identifiers)
    assert len(run.sent) == 2  # 1 per candidate
    assert "Matrix / Runout: INTD-92346 352665 TB" in run.stdout


@recipe("A3", "works, costly")
def test_a3_versions_then_credits_and_runouts(discogs: World) -> None:
    versions, outside, compare = commands("A3")
    run = discogs.run(versions)
    assert len(run.sent) == 1 + pages(len(VERSIONS))
    assert dict(run.sent)["/masters/3719/versions"]["sort"] == "released"
    assert run.stdout.count(" · have ") == len(VERSIONS)
    # What the entry says not to settle by the first row: retail CDs that share
    # the earliest year, and a promo with no year.
    tied = [ref for ref in run.refs() if run.row(ref).startswith(f"{ref} 1994 US")]
    retail = [ref for ref in tied if "CD, Album ·" in run.row(ref)]
    assert retail[:2] == ["@r847868", "@r900001"]
    undated = run.row(f"@r{UNDATED}")
    assert undated.startswith(f"@r{UNDATED} US · ")
    assert "Promo" in undated
    assert "Next page:" not in run.stdout  # every version read
    run = discogs.run(outside)
    assert len(run.sent) == 1  # 1 per 100 rows
    (alone,) = (ref for ref in run.refs() if "→ @m" not in run.row(ref))
    assert alone == f"@r{UNGROUPED}"
    assert " 1993 US" in run.row(alone)
    # The candidates' own pages: one is earlier than the master's year, one
    # still has no date.
    shown = discogs.run(["get", "release", alone, f"@r{UNDATED}", "-c"]).stdout
    first, second = shown.split(f"@r{UNDATED} [release]")
    assert "(1993)" in first
    assert "Master:" not in first
    assert "Format: CD (Album, Promo)" in second
    assert "1994" not in second
    run = discogs.run(compare)
    assert len(run.sent) == 2  # 1 per release
    for line in (
        "Notes:",
        "Mastered By: Tom Baker (2)",
        "Matrix / Runout:",
        "Mastered At: Future Disc [@l265644]",
    ):
        assert run.stdout.count(line) == 2


# The releases of the pressings guide's worked comparison, with the runout and
# the plant each entry gives, and one more edition with their barcode, which
# the filters of its search leave out. `ARC` can also start a runout.
_COMPARED = {
    847868: ("[SRC logo]  3 92346-2 SRC**01 M2S3", "Specialty Records Corporation"),
    10521246: (
        "[wea mfg. OLYPHANT Logo] W2510 5 IND 92346-2 02 M1S1",
        "WEA Mfg. Olyphant",
    ),
    12453760: ("[SRC logo]  3 92346-2 SRC**01 ARC ✳M3 S14", "Allied Record Company"),
}
_ARC_FIRST = [
    {
        "type": "Matrix / Runout",
        "value": "[SRC logo]  ARC  3 92346-2 SRC**01  ✳M3  S7",
        "description": "Variant 6",
    }
]
_FILTERED_OUT = 990010


def _matching_section() -> tuple[str, list[list[str]]]:
    """The guide's section on matching a copy, and the argv of its commands."""
    text = (_SKILLS_DIR / "pressings/references/pressings-guide.md").read_text("utf-8")
    section = text.split("\n## Matching a Copy to an Edition\n", 1)[1]
    section = section.split("\n## ", 1)[0]
    return section, [
        shlex.split(line, comments=True)[1:]
        for line in section.splitlines()
        if line.startswith("agent-discogs ")
    ]


def _shared_barcode_world(path: str, params: dict[str, str]) -> object:
    """`world`, where the editions of `_COMPARED` and `_FILTERED_OUT` share a
    barcode. As at Discogs, each filter of a search keeps the rows it matches."""
    if path == "/database/search":
        assert params["barcode"] == _SHARED_BARCODE
        rows: list[dict[str, Any]] = [
            {
                "id": i,
                "type": "release",
                "title": f"Nine Inch Nails - {TDS}",
                "country": "Japan" if i == _FILTERED_OUT else "US",
                "catno": "ATL-92346" if i == _FILTERED_OUT else "92346-2",
                "format": ["CD", "Album"],
                "master_id": 3719,
            }
            for i in (_FILTERED_OUT, *_COMPARED)
        ]
        rows = [
            row
            for row in rows
            if params.get("country", row["country"]) == row["country"]
            and params.get("catno", row["catno"]) == row["catno"]
            and params.get("format", "CD") in row["format"]
        ]
        return _page(rows, params, "results")
    release_id = int(path.removeprefix("/releases/"))
    runout, plant = _COMPARED[release_id]  # no other release is looked up
    return {
        **_release(847868),
        "id": release_id,
        "labels": [{**NOTHING, "catno": "92346-2"}],
        "identifiers": [
            {"type": "Barcode", "value": _SHARED_BARCODE},
            {"type": "Matrix / Runout", "value": runout, "description": "Variant 1"},
            *(_ARC_FIRST if release_id == 12453760 else []),
        ],
        "companies": [
            {"id": 1, "name": plant, "catno": "", "entity_type_name": "Pressed By"}
        ],
    }


def test_a_shared_barcode_is_settled_by_the_runout_or_left_a_tie(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The worked comparison of the pressings guide, as written."""
    discogs = World(monkeypatch, _shared_barcode_world)
    section, (search, compare, images) = _matching_section()

    run = discogs.run(search)
    ((_, sent),) = run.sent  # Discogs filters: one page, nothing scanned
    assert {"barcode", "format", "country", "catno"} <= sent.keys()
    assert sent["per_page"] == "10"
    candidates = run.refs()
    assert candidates == [f"@r{i}" for i in _COMPARED]
    # An edition with the same barcode that the filters hide.
    wider = [*search]
    for flag in ("--format", "--country", "--catno"):
        at = wider.index(flag)
        del wider[at : at + 2]
    assert set(discogs.run(wider).refs()) - {*candidates} == {f"@r{_FILTERED_OUT}"}

    run = discogs.run(compare)
    assert paths(run.sent) == [f"/releases/{i}" for i in _COMPARED]
    assert run.matching(_SHARED_BARCODE) == candidates  # proves none of them
    assert "https://img/" not in run.stdout
    entries = {entry["ref"]: entry for entry in run.json()}
    for release_id, (runout, plant) in _COMPARED.items():
        assert run.matching(runout) == run.matching(plant) == [f"@r{release_id}"]
        entry = entries[f"@r{release_id}"]
        assert runout in [each["value"] for each in entry["identifiers"]]
        assert entry["companies"] == [
            {"role": "Pressed By", "ref": "@l1", "name": plant}
        ]
        row = next(
            line
            for line in section.splitlines()
            if line.startswith(f"| @r{release_id}")
        )
        _, _, shown, pressed_by, _ = (cell.strip() for cell in row.split("|"))
        assert shown.strip("`") in runout
        assert pressed_by == plant
    # A decisive observation, then one that two entries carry.
    decisive, tie = "OLYPHANT", "92346-2 SRC**01"
    assert f"`{decisive}`" in section
    assert f"`{tie}`" in section
    assert run.matching(decisive) == ["@r10521246"]
    assert run.matching(tie) == ["@r847868", "@r12453760"]
    # The clue to ask for, wherever a variant has it.
    assert "`ARC`" in section
    for ref in run.matching(tie):
        runouts = [each["value"] for each in entries[ref]["identifiers"][1:]]
        both = [True, True] if ref == "@r12453760" else [False]
        assert [" ARC " in each for each in runouts] == both

    run = discogs.run(images)
    assert run.sent == []
    assert run.matching("https://img/") == ["@r847868", "@r12453760"]

    # A cap that stops the batch names the first candidate not compared.
    discogs.cold()
    cap = compare.index("--max-requests") + 1
    run = discogs.run([*compare[:cap], "2", *compare[cap + 1 :]])
    assert len(run.sent) == 2
    assert run.json()[-1] == {
        "position": 3,
        "ref": candidates[2],
        "stop_reason": "max_requests",
    }


def test_matching_a_copy_reads_each_entry_once_and_whole(
    discogs: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    """The commands of the pressings guide's checklist: what they cost, and
    that each kind of evidence it weighs reaches the output as recorded."""
    _, (_, compare, images) = _matching_section()
    recorded = [
        ("Barcode", "0 06949", "Printed"),
        ("Barcode", "006949", "Sticker"),
        ("Matrix / Runout", "92346-2 SRC**01 M1S1", "Variant 1"),
        ("Mastering SID Code", "IFPI L901", "Variant 1"),
        ("Mould SID Code", "IFPI 2U4L", "Variant 1"),
        ("Matrix / Runout", "92346-2 SRC**01 M2S3", "Variant 2"),
        ("Label Code", "LC 0392", None),
    ]
    entry = {
        **_release(847868),
        "labels": [NOTHING, {"id": 27031, "name": "TVT Records", "catno": "TVT 9"}],
        "identifiers": [
            {"type": kind, "value": value, "description": description}
            for kind, value, description in recorded
        ],
    }
    # Two other CDs with the same barcode, no runout and no company.
    for release_id in (10521246, 12453760):
        rival = {
            **_release(847868),
            "id": release_id,
            "identifiers": [{"type": "Barcode", "value": "0 06949"}],
            "companies": [],
        }
        monkeypatch.setitem(TRACK_RELEASES, release_id, rival)
    monkeypatch.setitem(TRACK_RELEASES, 847868, entry)

    run = discogs.run(compare)
    assert len(run.sent) == 3  # 1 per candidate
    full, silent, _ = run.json()
    assert [
        (each["type"], each["value"], each.get("description"))
        for each in full["identifiers"]
    ] == recorded
    assert [label["catno"] for label in full["labels"]] == ["INT-92346", "TVT 9"]
    assert full["companies"][0]["role"] == "Mastered At"
    assert [each["type"] for each in silent["identifiers"]] == ["Barcode"]
    assert "companies" not in silent  # silent, not different
    assert not {"images", "notes", "credits"} & full.keys()

    # What the checklist reads next is in the same responses.
    run = discogs.run([*compare, "--include", "notes"])
    assert run.sent == []
    assert run.json()[0]["notes"] == "Mastered at Future Disc."
    run = discogs.run(images)
    assert run.sent == []
    assert run.json()[0]["images"][0]["uri"] == "https://img/847868.jpg"


@recipe("A5", "works")
def test_a5_catalog_number_on_a_label(discogs: World) -> None:
    (search,) = commands("A5")
    run = discogs.run(search)
    assert len(run.sent) == 1
    assert run.sent[0][1]["catno"] == "INT-92346"
    assert "Nothing Records INT-92346" in run.row("@r847868")


@recipe("A6", "works")
def test_a6_identifiers_and_notes(discogs: World) -> None:
    (get,) = commands("A6")
    run = discogs.run(get)
    assert len(run.sent) == 1
    assert "Notes: Mastered at Future Disc." in run.stdout
    assert f"Barcode: {_SHARED_BARCODE}" in run.stdout
    assert "Mastered At: Future Disc [@l265644]" in run.stdout


@recipe("A7", "works, costly", "not possible")
def test_a7_runout_and_sleeve_disagree(discogs: World) -> None:
    search, compare = commands("A7")
    run = discogs.run(search)
    assert len(run.sent) == 1
    assert run.sent[0][1]["barcode"] == _SHARED_BARCODE
    candidates = run.refs()
    assert candidates == ["@r847868", "@r900003"]
    run = discogs.run(compare)
    # 1 per edition, and no other release.
    assert paths(run.sent) == ["/releases/847868", "/releases/900003"]
    # What every candidate carries, the barcode included, decides nothing.
    assert run.matching(_SHARED_BARCODE) == run.matching("Future Disc") == candidates
    # Clues seen on the copy, which no response carries as such: the runout
    # read off the disc, and the catalog number in a seller's photo.
    runout, sleeve = "INTD-92346 847868 TB", '"INTSD-92346"'
    assert run.matching(runout) == ["@r847868"]
    assert run.matching(sleeve) == ["@r900003"]  # no edition fits both: unresolved
    # What a photo of both together could show instead: one edition fits both.
    assert run.matching("INTD-92346 900003 TB") == run.matching(sleeve)
    assert run.matching('"INT-92346"') == run.matching(runout)
    # The evidence it asks for, and no image or credit.
    assert all(
        {"identifiers", "companies", "notes"} <= entry.keys()
        and not {"images", "credits"} & entry.keys()
        for entry in run.json()
    )


@recipe("E4", "works, costly")
def test_e4_one_search_per_barcode(discogs: World) -> None:
    (search,) = commands("E4")
    run = discogs.run(search)
    assert len(run.sent) == 1
    assert run.refs() == ["@r847868", "@r900003"]
    assert discogs.run(["--cached", *search]).sent == []


@recipe("F1", "works, costly")
def test_f1_track_counts_then_durations(discogs: World) -> None:
    search, compare, tracks = commands("F1")
    assert len(discogs.run(search).sent) == 1
    run = discogs.run(compare)
    assert len(run.sent) == 2  # 1 per candidate
    assert run.stdout.count("Tracks: 14 (65:06)") == 2
    run = discogs.run(tracks)
    assert run.sent == []
    assert "14. Hurt (4:39)" in run.stdout


@recipe("F2", "works")
def test_f2_master_year(discogs: World) -> None:
    (get,) = commands("F2")
    run = discogs.run(get)
    assert paths(run.sent) == ["/releases/352665", "/masters/3719"]
    assert "Master: @m3719 (1994)" in run.stdout


# collection:


@recipe("A4", "works", "works, costly")
def test_a4_owned_pressings_then_their_price(discogs: World) -> None:
    owned_pressings, price = commands("A4")
    run = discogs.run(owned_pressings)
    assert len(run.sent) == 1 + pages(COLLECTION) + 1
    assert run.stdout.startswith("@m3719 owned ×3 in 2 releases\n")  # noqa: RUF001
    run = discogs.run(price)
    assert len(run.sent) == 3 * 2
    assert run.stdout.count("Very Good Plus (VG+):") == 2


@recipe("B1", "works")
def test_b1_records_by_genre_and_format(discogs: World) -> None:
    (scan,) = commands("B1")
    run = discogs.run(scan)
    assert len(run.sent) == 2 + pages(COLLECTION)
    vinyl_jazz = [n for n in range(COLLECTION) if jazz(n) and not cd(n)]
    assert run.refs() == [f"@r{copy_of(n)}" for n in vinyl_jazz]


@recipe("B2", "works")
def test_b2_counts_by_decade(discogs: World) -> None:
    (count,) = commands("B2")
    run = discogs.run(count)
    assert len(run.sent) == 1 + pages(COLLECTION)
    decades = Counter(f"{year_of(n) // 10 * 10}s" for n in range(COLLECTION))
    for decade, records in decades.items():
        assert f"\n{decade}: {records}\n" in run.stdout


@recipe("B3", "works", "works, costly")
def test_b3_random_record(discogs: World, monkeypatch: pytest.MonkeyPatch) -> None:
    def last(population: range, k: int) -> list[int]:
        return list(population)[-k:]

    monkeypatch.setattr(random, "sample", last)
    anywhere, in_folder, in_genre = commands("B3")
    run = discogs.run(anywhere)  # the pick is on the last page
    assert len(run.sent) == 2 + 1 + 1
    assert run.row(f"@r{copy_of(COLLECTION - 1)} ")
    discogs.cold()
    run = discogs.run(in_folder)
    assert len(run.sent) == 2 + 1
    assert run.row("@r352665").endswith("folder CDs · added 2026-02-01")
    discogs.cold()
    run = discogs.run(in_genre)
    assert len(run.sent) == 2 + pages(COLLECTION)
    last_jazz = max(n for n in range(COLLECTION) if jazz(n))
    assert run.row(f"@r{copy_of(last_jazz)} ")


@recipe("B4", "works")
def test_b4_duplicates(discogs: World) -> None:
    releases, masters = commands("B4")
    run = discogs.run(releases)
    assert len(run.sent) == 2 + pages(COLLECTION)
    assert "owned ×2 · folders CDs, Uncategorized" in run.row("@r847868")  # noqa: RUF001
    run = discogs.run(masters)
    assert run.sent == []
    assert "\n@m3719 owned ×3 in 2 releases\n" in run.stdout  # noqa: RUF001


@recipe("B5", "works")
def test_b5_any_pressing_owned(discogs: World) -> None:
    search, owned_pressings = commands("B5")
    run = discogs.run(search)
    assert len(run.sent) == 1
    assert run.row("@m3719")
    run = discogs.run(owned_pressings)
    assert len(run.sent) == 1 + pages(COLLECTION) + 1
    assert run.stdout.startswith("@m3719 owned ×3 in 2 releases\n")  # noqa: RUF001


@recipe("B6", "works, costly")
def test_b6_export_with_genres_styles_and_year(discogs: World) -> None:
    (export,) = commands("B6")
    first = discogs.run(export)
    second = discogs.run(page(export, 2))
    assert len(first.sent) + len(second.sent) == 2 + pages(COLLECTION)
    rows = first.json()["results"] + second.json()["results"]
    assert len(rows) == COLLECTION
    assert rows[5]["genres"] == ["Jazz"]
    assert rows[5]["styles"] == ["Hard Bop"]
    assert rows[5]["year"] == year_of(5)


@recipe("B7", "works, costly")
def test_b7_back_up_the_three_categories(
    discogs: World, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (everything,) = commands("B7")
    monkeypatch.chdir(tmp_path)
    run = discogs.run(everything)
    assert len(run.sent) == 3 + pages(COLLECTION) + pages(WANTS) + pages(1) + 1
    files = [
        json.loads(Path(line.partition(" saved to ")[2]).read_text("utf-8"))
        for line in run.stdout.splitlines()
    ]
    assert [(f["backup_type"], f["count"]) for f in files] == [
        ("collection", COLLECTION),
        ("wantlist", WANTS),
        ("lists", 1),
    ]
    assert len(discogs.run(everything).sent) == len(run.sent)  # never cached


@recipe("B8", "works")
def test_b8_shelf_from_custom_fields(discogs: World) -> None:
    (scan,) = commands("B8")
    run = discogs.run(scan)
    assert len(run.sent) == 3 + pages(COLLECTION)
    assert run.row("@r847868").endswith(
        "folder CDs · added 2026-01-01 · Media Condition: VG+ · Shelf: A3"
    )


@recipe("B9", "works")
def test_b9_recently_added(discogs: World) -> None:
    (newest,) = commands("B9")
    run = discogs.run(newest)
    assert len(run.sent) == 3
    assert run.sent[-1][1] | {"sort": "added", "sort_order": "desc"} == run.sent[-1][1]


@recipe("B11", "works")
def test_b11_sorted_by_artist(discogs: World) -> None:
    (sort,) = commands("B11")
    run = discogs.run(sort)
    assert len(run.sent) == 3
    assert run.sent[-1][1]["sort"] == "artist"  # Discogs does the ordering
    assert len(discogs.run(run.continuation()).sent) == 1


@recipe("B12", "works, costly")
def test_b12_mirror_keyed_on_instance_id(discogs: World) -> None:
    mirror, details = commands("B12")
    run = discogs.run(mirror)
    assert len(run.sent) == 1 + pages(COLLECTION)
    document = run.json()
    assert document["collection"]["complete"] is True
    groups = {group["ref"]: group["instances"] for group in document["groups"]}
    copies = [copy for group in groups.values() for copy in group]
    assert len({copy["instance_id"] for copy in copies}) == COLLECTION
    assert [copy["instance_id"] for copy in groups["@r847868"]] == [10_000, 10_140]
    # The listing's ids, each once, are the same refs: no second read.
    rows = [
        row
        for number in range(1, pages(COLLECTION) + 1)
        for row in discogs.run(
            page(shlex.split("get collection --json --full --limit 100"), number)
        ).json()["results"]
    ]
    assert list(dict.fromkeys(f"@r{row['id']}" for row in rows)) == list(groups)

    run = discogs.run(details)
    assert paths(run.sent) == ["/releases/847868", "/releases/352665"]  # not 3 copies
    records = [json.loads(line) for line in run.stdout.splitlines()]
    assert [(r["kind"], r["ref"]) for r in records] == [
        ("result", "@r847868"),
        ("result", "@r352665"),
    ]
    assert all("identifiers" in record["result"] for record in records)
    assert not any({"tracklist", "credits"} & r["result"].keys() for r in records)
    assert discogs.run(details).sent == []

    # A read that stops short says so, and a rerun sends the rest.
    discogs.cold()
    part = discogs.run([*mirror, "--max-requests", "2"]).json()["collection"]
    assert (part["complete"], part["records_read"]) == (False, 100)
    run = discogs.run(mirror)
    assert run.json()["collection"]["complete"] is True
    assert len(run.sent) == pages(COLLECTION) - 1


# The copies of the docs' example on adding release details: two copies of one
# pressing and one of another pressing of the same master.
_COPIES = [0, 1, 140]


class _Enrichment:
    """The commands of the docs section on adding release details to copies, run
    as written in `directory` over a collection of `records`; the first runs at
    once. Discogs answers 404 for the path `missing`."""

    def __init__(
        self,
        monkeypatch: pytest.MonkeyPatch,
        directory: Path,
        records: list[dict[str, Any]],
    ) -> None:
        self.missing = ""
        self._directory = directory

        def _answer(path: str, params: dict[str, str]) -> object:
            if _FOLDER.fullmatch(path):
                return _page(records, params, "releases")
            if path == self.missing:
                return httpx2.Response(404, json={"message": "Release not found."})
            return world(path, params)

        self.discogs = World(monkeypatch, _answer)
        text = (REPO_ROOT / "docs/commands.md").read_text("utf-8")
        section = text.split("\n#### Adding release details to your copies\n", 1)[1]
        section = section.split("\n#### ", 1)[0]
        blocks = re.findall(
            r"^ *```bash\n(.*?)^ *```$", section, re.MULTILINE | re.DOTALL
        )
        listing, self._lookup, self._join, self._remaining = blocks
        self._run(listing)

    def _run(
        self, command: str, refs: tuple[str, ...] = (), cap: int | None = None
    ) -> Run:
        """Run `command` with its redirection, on `refs` and under `cap` when
        given in place of its own."""
        text, mode, file = re.split(r" (>>?) ", command.strip())
        argv = shlex.split(text)[1:]
        if refs:
            argv = [*argv[:2], *refs, *(a for a in argv[2:] if a[0] != "@")]
        if cap is not None:
            argv[argv.index("--max-requests") + 1] = str(cap)
        run = self.discogs.run(argv, exit_code=1 if self.missing else 0)
        with (self._directory / file).open(
            "a" if mode == ">>" else "w", encoding="utf-8"
        ) as output:
            output.write(run.stdout)
        return run

    def look_up(self, *refs: str, cap: int | None = None) -> Run:
        return self._run(self._lookup, refs, cap)

    def write(self, line: str) -> None:
        (self._directory / "details.jsonl").write_text(line, encoding="utf-8")

    def remaining(self) -> list[str]:
        """The refs the last `join()` left without a result."""
        return run_doc_filter(
            self._directory, self._remaining, "jq -r '' collection.json"
        ).splitlines()

    def join(self) -> dict[str, Any]:
        run_doc_filter(
            self._directory,
            self._join,
            "jq -n --slurpfile copies copies.json --slurpfile details details.jsonl "
            "'' > collection.json",
        )
        return json.loads((self._directory / "collection.json").read_text("utf-8"))

    def kinds(self) -> list[tuple[int | None, str]]:
        return [
            (copy["instance_id"], copy["detail"]["kind"])
            for copy in self.join()["copies"]
        ]


@pytest.mark.parametrize(
    "example",
    [
        "",
        "agent-discogs get collection --random",
        "jq -r '.' collection.json; agent-discogs get collection",
        'jq -r "$(agent-discogs get collection)" collection.json',
    ],
)
def test_unexpected_collection_example_never_runs_the_cli(
    example: str, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cli_marker: Path
) -> None:
    mirror = _Enrichment(monkeypatch, tmp_path, [_record(0)])
    mirror._remaining = example
    with pytest.raises(ValueError, match="Unexpected shell example"):
        mirror.remaining()
    assert not cli_marker.exists()


def test_command_after_the_join_never_runs_the_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path, cli_marker: Path
) -> None:
    mirror = _Enrichment(monkeypatch, tmp_path, [_record(0)])
    mirror.write("")
    mirror._join += "\nagent-discogs get collection"
    with pytest.raises(ValueError, match="Unexpected shell example"):
        mirror.join()
    assert not cli_marker.exists()


def test_release_details_reach_every_copy(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mirror = _Enrichment(monkeypatch, tmp_path, [_record(n) for n in _COPIES])
    run = mirror.look_up()
    assert paths(run.sent) == ["/releases/847868", "/releases/352665"]
    joined = mirror.join()
    assert joined["collection"]["complete"] is True
    copies = {copy["instance_id"]: copy for copy in joined["copies"]}
    assert len(joined["copies"]) == len(copies) == 3
    for n in _COPIES:
        copy = copies[10_000 + n]
        assert copy["identified"] is True
        assert copy["id"] == copy_of(n)
        assert copy["folder_id"] == _record(n)["folder_id"]
        assert copy["detail"]["result"]["ref"] == f"@r{copy_of(n)}"
        assert f"INTD-92346 {copy_of(n)} TB" in json.dumps(copy["detail"])

    # By master the three copies are one group, of two releases; the listing
    # has a row for each.
    get = ["get", "collection", "--json", "--full"]
    (album,) = mirror.discogs.run([*get, "--distinct", "master"]).json()["groups"]
    assert album["ref"] == "@m3719"
    assert len(album["instances"]) == 3
    assert {copy["id"] for copy in album["instances"]} == {847868, 352665}
    assert len(mirror.discogs.run(get).json()["results"]) == 3


def test_a_copy_without_its_detail_stays_and_says_so(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    mirror = _Enrichment(monkeypatch, tmp_path, [_record(n) for n in (*_COPIES, 5)])
    refs = ("@r847868", "@r352665", "@r2005")
    # The whole command failed: no lookup started.
    mirror.write('{"error":{"code":"auth_required","message":"m"}}\n')
    first, second = (10_000, "result"), (10_140, "result")
    assert {kind for _, kind in mirror.kinds()} == {"not read"}
    assert sorted(mirror.remaining()) == sorted(refs)  # 4 copies, 3 releases

    # The cap stops the batch after one release, which has two of the copies.
    assert len(mirror.look_up(*refs, cap=1).sent) == 1
    stopped = [first, second, (10_001, "incomplete"), (10_005, "not read")]
    assert mirror.kinds() == stopped
    reasons = [c["detail"].get("stop_reason") for c in mirror.join()["copies"]]
    assert reasons == [None, None, "max_requests", None]

    # The rest, without the release already read: one lookup fails.
    rest = mirror.remaining()
    assert sorted(rest) == ["@r2005", "@r352665"]
    mirror.missing = "/releases/352665"
    assert len(mirror.look_up(*rest).sent) == 2
    failed = [first, second, (10_001, "error"), (10_005, "result")]
    assert mirror.kinds() == failed
    assert mirror.remaining() == ["@r352665"]

    # A result stands, whatever a later run says of the same release.
    mirror.discogs.cold()
    mirror.missing = "/releases/847868"
    mirror.look_up(*refs)
    assert mirror.kinds() == [first, second, (10_001, "result"), (10_005, "result")]
    assert mirror.remaining() == []


def test_copies_without_an_instance_id_are_flagged_not_merged(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    unidentified = {**_record(140), "instance_id": None}
    records = [_record(0), unidentified, unidentified]
    mirror = _Enrichment(monkeypatch, tmp_path, records)
    mirror.write("")  # nothing looked up yet
    assert {kind for _, kind in mirror.kinds()} == {"not read"}
    assert mirror.remaining() == ["@r847868"]
    assert len(mirror.look_up("@r847868").sent) == 1
    copies = mirror.join()["copies"]
    assert [copy["identified"] for copy in copies] == [True, False, False]
    assert {copy["detail"]["kind"] for copy in copies} == {"result"}


@recipe("C1", "works")
def test_c1_collection_value(discogs: World) -> None:
    (value,) = commands("C1")
    run = discogs.run(value)
    assert len(run.sent) == 3
    assert run.stdout == (
        "Collection value (EUR): min 310.00 · median 455.50 · max 1020.00\n"
    )


@recipe("C2", "not possible", "works, costly")
def test_c2_folder_estimate(discogs: World) -> None:
    folder, price = commands("C2")
    run = discogs.run(folder)
    assert len(run.sent) == 3 + 1
    grades = {
        copy["ref"]: copy["fields"]["Media Condition"] for copy in run.json()["results"]
    }
    assert grades == {"@r847868": "VG+", "@r352665": "VG"}
    run = discogs.run(price)
    assert len(run.sent) == 3 * 2
    # The first copy's grade has a suggestion, the second's has none, so a sum
    # covers one copy of two.
    first, second = run.stdout.split("@r352665")
    assert "Very Good Plus (VG+):          EUR 24.50" in first
    assert "(VG):" not in second
    assert "(VG+):" in second


@recipe("C3", "works, costly")
def test_c3_lowest_prices_in_dollars(discogs: World) -> None:
    collection, stats = commands("C3")
    assert len(discogs.run(collection).sent) == 2 + 1
    run = discogs.run(stats)
    assert len(run.sent) == 2 * 2
    assert {params.get("curr_abbr") for _, params in run.sent} == {None, "USD"}
    assert run.row("@r352665").endswith("for sale: 1 from USD 30.00")
    # Asking prices only: nothing here says what a copy in some grade is worth.
    assert not any("price_suggestions" in path for path in paths(run.sent))
    assert not any(grade in run.stdout for grade in GRADES)


@recipe("D6", "works, costly")
def test_d6_label_catalogue_marked_owned(discogs: World) -> None:
    (catalogue,) = commands("D6")
    first = discogs.run(catalogue)
    second = discogs.run(first.continuation())
    assert len(first.sent) + len(second.sent) == 1 + pages(LABEL_ROWS)
    assert first.row("@r3002").endswith("· not owned")
    # One release, two numbers on two pages, and the same two copies marked on
    # both rows.
    rows = [run.row("@r847868") for run in (first, second)]
    assert "INT-92346" in rows[0]
    assert "INTV-92346" in rows[1]
    assert all(row.endswith("· owned ×2") for row in rows)  # noqa: RUF001
    refs = first.refs() + second.refs()
    assert (len(refs), len(set(refs))) == (LABEL_ROWS, LABEL_ROWS - 1)
    # Two releases that share a number stay two.
    assert "NOTHING 3002" in first.row("@r3002")
    assert "NOTHING 3002" in first.row("@r3003")


@recipe("F5", "works")
def test_f5_distinct_artists(discogs: World) -> None:
    (count,) = commands("F5")
    run = discogs.run(count)
    assert len(run.sent) == 1 + pages(COLLECTION)
    artists = {artist_of(n)["id"] for n in range(COLLECTION)}
    assert run.json()["distinct"] == len(artists)
    assert len(run.json()["counts"]) == 10


@recipe("G4", "works, costly")
def test_g4_top_label_then_what_is_missing(discogs: World) -> None:
    count, catalogue = commands("G4")
    run = discogs.run(count)
    assert len(run.sent) == 1 + pages(COLLECTION)
    on_nothing = sum(label_of(n) == NOTHING for n in range(COLLECTION))
    assert f"\nNothing Records [@l647]: {on_nothing}\n" in run.stdout
    run = discogs.run(catalogue)
    assert len(run.sent) == 1 + 1
    assert run.row("@r3002").endswith("· not owned")


# marketplace:


@recipe("C4", "works")
def test_c4_suggested_price_per_grade(discogs: World) -> None:
    (price,) = commands("C4")
    run = discogs.run(price)
    assert len(run.sent) == 3
    assert "Very Good Plus (VG+):          EUR 24.50" in run.stdout


@recipe("C5", "works")
def test_c5_for_sale_count_and_lowest_price(discogs: World) -> None:
    (stats,) = commands("C5")
    run = discogs.run(stats)
    assert len(run.sent) == 2
    assert run.row("@r847868").endswith("want 1,355 · for sale: 45 from EUR 0.80")


@recipe("C6", "works, costly")
def test_c6_cheapest_pressing(discogs: World) -> None:
    (versions,) = commands("C6")
    run = discogs.run(versions)
    assert len(run.sent) == 2 + len(VINYL)
    stats = [params for path, params in run.sent if "/stats/" in path]
    assert [params["curr_abbr"] for params in stats] == ["EUR"] * len(VINYL)
    for release_id in VINYL:
        sale = for_sale(release_id)
        tail = (
            f"for sale: {sale} from EUR {lowest(release_id):.2f}"
            if sale
            else "for sale: 0"
        )
        assert run.row(f"@r{release_id}").endswith(tail)


@recipe("C8", "works", "works, costly")
def test_c8_have_and_want(discogs: World) -> None:
    one, collection, several = commands("C8")
    run = discogs.run(one)
    assert len(run.sent) == 2
    assert "have 7,618 · want 1,355" in run.row("@r847868")
    assert len(discogs.run(collection).sent) == 2 + 1
    run = discogs.run(several)
    assert paths(run.sent) == ["/releases/352665", "/marketplace/stats/352665"]


@recipe("D1", "works", "works, costly")
def test_d1_wantlist_then_rows_to_filter(discogs: World) -> None:
    listing, full = commands("D1")
    run = discogs.run(listing)
    assert len(run.sent) == 1 + 1
    assert run.row("@r352665").startswith('@r352665 "Nine Inch Nails - The Downward')
    run = discogs.run(full)
    assert run.sent == []  # the same page, cached
    assert run.json()["results"][0]["basic_information"]["genres"] == ["Jazz"]
    assert len(discogs.run(page(full, 2)).sent) == pages(WANTS) - 1


@recipe("D2", "works, costly", "not possible")
def test_d2_wants_under_a_price(discogs: World) -> None:
    (check,) = commands("D2")
    run = discogs.run(check)
    kept, checked = [], 0
    for n in range(WANTS):
        if len(kept) == 5:
            break
        checked += 1
        release_id = want_of(n)
        if for_sale(release_id) and lowest(release_id) <= 25:
            kept.append(f"@r{release_id}")
    assert len(run.sent) == 1 + 1 + checked
    assert run.refs() == kept


@recipe("D4", "works, costly", "not possible")
def test_d4_one_seller_and_my_wants(discogs: World) -> None:
    (inventory,) = commands("D4")
    run = discogs.run(inventory)
    assert len(run.sent) == 1 + pages(WANTS) + pages(LISTINGS)
    listed = [LISTED.get(n, 6000 + n) for n in range(LISTINGS)]
    assert run.refs() == [f"@r{release}" for release in listed if wanted(release)]


@recipe("D5", "works")
def test_d5_barcode_on_my_wantlist(discogs: World) -> None:
    (search,) = commands("D5")
    run = discogs.run(search)
    assert len(run.sent) == 1 + 1 + pages(WANTS)
    assert run.row("@r900003").endswith("· wanted")
    assert run.row("@r847868").endswith("· not wanted")


@recipe("E1", "works, costly", "not possible")
def test_e1_listings_then_suggestions(discogs: World) -> None:
    inventory, price = commands("E1")
    run = discogs.run(inventory)
    assert paths(run.sent) == ["/users/me/inventory"]
    row = run.json()["results"][2]
    assert (row["price"], row["condition"]) == (22.0, "VG+")
    assert len(discogs.run(price).sent) == 3 * 2


@recipe("E2", "works", "works, costly")
def test_e2_thumbnails_then_full_images(discogs: World) -> None:
    inventory, release = commands("E2")
    run = discogs.run(inventory)
    assert len(run.sent) == 1
    thumbnails = [row["release"]["thumbnail"] for row in run.json()["results"]]
    assert thumbnails[0] == "https://img/6000-150.jpg"
    run = discogs.run(release)
    assert len(run.sent) == 1
    assert run.json()["images"][0]["uri"] == "https://img/847868.jpg"


@recipe("E5", "works, costly")
def test_e5_duplicate_listings(discogs: World) -> None:
    (inventory,) = commands("E5")
    runs = [discogs.run(inventory), discogs.run(page(inventory, 2))]
    assert sum(len(run.sent) for run in runs) == pages(LISTINGS)
    refs = Counter(row["ref"] for run in runs for row in run.json()["results"])
    assert [ref for ref, n in refs.items() if n > 1] == ["@r6020"]


# core:


@recipe("F3", "works")
def test_f3_names_as_sent(discogs: World) -> None:
    (names,) = commands("F3")
    run = discogs.run(names)
    assert len(run.sent) == 1
    assert "Mastered By: Tom Baker (2) [@a31]" in run.stdout


@recipe("G1", "works, costly")
def test_g1_produced_and_engineered(discogs: World) -> None:
    produced, search, roles = commands("G1")
    run = discogs.run(produced)
    assert len(run.sent) == 60  # the name + 59 of the 65 discography pages
    assert run.stdout.count("· Producer") == 59
    run = discogs.run(search)
    assert len(run.sent) == 1
    assert run.sent[0][1]["credit"] == "Flood"
    assert "@r847868" in run.refs()
    run = discogs.run(roles)
    assert len(run.sent) == 1
    assert "Producer: Flood [@a20661]" in run.stdout


@recipe("G3", "works")
def test_g3_label_catalogue(discogs: World) -> None:
    (catalogue,) = commands("G3")
    first = discogs.run(catalogue)
    second = discogs.run(first.continuation())
    assert len(first.sent) + len(second.sent) == 1 + pages(LABEL_ROWS)
    rows = first.refs() + second.refs()
    assert len(rows) == LABEL_ROWS


@recipe("I1", "works, costly")
def test_i1_one_paced_run_or_capped_ones(discogs: World) -> None:
    paced, first_run, continued = commands("I1")
    run = discogs.run(paced)
    assert len(run.sent) == 1 + pages(FLOOD_ROWS)
    assert run.stdout.count("· Producer") == FLOOD_ROWS // 100
    discogs.run(["cache", "clear"])
    run = discogs.run(first_run)
    assert len(run.sent) == 60
    assert "scan stopped at --max-requests 60" in run.stdout.splitlines()[0]
    assert run.continuation() == continued
    run = discogs.run(continued)
    assert len(run.sent) == pages(FLOOD_ROWS) - 59  # the header is cached
    assert run.stdout.count("· Producer") == FLOOD_ROWS // 100 - 59


@recipe("I2", "works")
def test_i2_no_username_needed(discogs: World) -> None:
    (wantlist,) = commands("I2")
    run = discogs.run(wantlist)
    assert paths(run.sent) == ["/oauth/identity", "/users/me/wants"]
    assert run.stdout.startswith("Wantlist: me ")


@recipe("I3", "works, costly", "works")
def test_i3_date_window_then_details_from_the_cache(discogs: World) -> None:
    scan, details = commands("I3")
    window = [f"@r{i}" for i, added in ADDED.items() if added >= "2026-07-08"]
    run = discogs.run(scan)
    assert run.refs() == window
    assert "Boundary: @r352665 · added 2005-01-04T07:17:26Z" in run.stdout
    assert len(run.sent) == pages(len(ADDED)) + len(window) + 1
    picks = [arg for arg in details if arg.startswith("@")]
    assert set(picks) < set(window)
    for noun in ("credits", "identifiers"):
        assert discogs.run(["get", noun, *picks]).sent == []
    run = discogs.run(details)
    assert run.sent == []
    for pick in picks:
        assert run.fitting(f"INTD-92346 {pick[2:]} TB") == [pick]


def test_i3_capped_window_is_partial(discogs: World) -> None:
    scan, details = commands("I3")
    capped = [*scan[:-1], "3"]
    assert scan[-2] == "--max-requests"
    run = discogs.run(capped)
    assert len(run.sent) == 3
    assert run.refs() == ["@r900005", "@r900004"]  # 900003 is in the window too
    assert "Stopped at --max-requests 3: the result may be incomplete" in run.stdout
    # Only the pick the scan did not reach is asked for.
    assert paths(discogs.run(details).sent) == ["/releases/900003"]
    run = discogs.run(capped)
    assert paths(run.sent) == ["/releases/352665"]  # the release that ends it
    assert run.refs() == ["@r900005", "@r900004", "@r900003"]
    assert "Stopped at" not in run.stdout


def test_i3_window_without_an_older_release(discogs: World) -> None:
    scan, _ = commands("I3")
    run = discogs.run([*scan, "--added-since", "2004-01-01"])
    assert "Boundary:" not in run.stdout
    assert len(run.sent) == pages(len(ADDED)) + len(ADDED)


def test_i3_fresh_reuses_no_lookup(discogs: World) -> None:
    scan, details = commands("I3")
    discogs.run(["--fresh", *scan])  # stores nothing
    assert len(discogs.run(details).sent) == 2
    discogs.run(scan)
    assert len(discogs.run(["--fresh", *details]).sent) == 2


# tracks:


@recipe("G2", "works")
def test_g2_releases_with_a_track(discogs: World) -> None:
    (search,) = commands("G2")
    run = discogs.run(search)
    assert len(run.sent) == 1
    assert run.sent[0][1]["track"] == "Hurt"
    # `Hurt` on three editions of the album, then `Hurt (Quiet)`.
    assert run.refs() == ["@r847868", "@r4672193", "@r865067", "@r805767"]


@recipe("G5", "works, costly")
def test_g5_b_side_on_one_edition_of_the_album(discogs: World) -> None:
    albums, singles, single, on_albums, album, deluxe = commands("G5")
    run = discogs.run(albums)
    assert len(run.sent) == 1
    assert [line.split()[0] for line in run.stdout.splitlines()[2:4]] == [
        "@m3719",
        "@m3755",
    ]
    run = discogs.run(singles)
    assert len(run.sent) == 1
    assert run.row("@m52597")
    run = discogs.run(single)
    assert len(run.sent) == 1
    assert "Main release: @r4403" in run.stdout
    assert "\n  5. Memorabilia\n" in run.stdout  # untimed: no duration printed
    run = discogs.run(on_albums)
    assert len(run.sent) == 1
    assert run.refs() == ["@r865067"]
    run = discogs.run(album)
    assert len(run.sent) == 1
    assert "Main release: @r847868" in run.stdout
    assert "Memorabilia" not in run.stdout
    run = discogs.run(deluxe)
    assert len(run.sent) == 1
    assert "  2-9. Memorabilia (7:22)" in run.stdout


@recipe("G6", "works, costly")
def test_g6_bonus_track_of_an_edition(discogs: World) -> None:
    master, versions, tracks, editions = commands("G6")
    main = discogs.run(master)
    assert len(main.sent) == 1
    assert "Main release: @r847868" in main.stdout
    run = discogs.run(versions)
    assert paths(run.sent) == ["/masters/3719/versions"]  # the title is cached
    assert run.refs() == ["@r4672193"]
    assert "1994 Japan" in run.row("@r4672193")
    run = discogs.run(tracks)
    assert len(run.sent) == 1
    baseline, edition = (
        dict(re.findall(r"^  (\S+)\. (.*) \(\d+:\d+\)$", text, re.MULTILINE))
        for text in (main.stdout, run.stdout)
    )
    # By title one track is new; by position every later one looks changed.
    assert set(edition.values()) - set(baseline.values()) == {
        "Dead Souls [Bonus Track]"
    }
    assert edition["10"] == "Dead Souls [Bonus Track]"
    assert edition["11"] == baseline["10"]
    run = discogs.run(editions)
    assert len(run.sent) == 1
    assert run.refs() == ["@r4672193", "@r865067"]


@recipe("G7", "works, costly")
def test_g7_track_on_a_compilation(discogs: World) -> None:
    search, discography, tracks = commands("G7")
    run = discogs.run(search)
    assert len(run.sent) == 1
    assert run.refs() == ["@r801435"]
    run = discogs.run(discography)
    assert len(run.sent) == 1 + pages(NIN_ROWS)
    assert run.row("@m61278").endswith("· TrackAppearance")
    assert run.row("@r9110").endswith("· Appearance")
    assert "@m53966" not in run.stdout
    run = discogs.run(tracks)
    assert len(run.sent) == 1
    assert "  4. Nine Inch Nails [@a3857] - Dead Souls (4:52)" in run.stdout


@recipe("G8", "works, costly")
def test_g8_guest_on_a_part_of_a_suite(discogs: World) -> None:
    search, roles, tracks = commands("G8")
    run = discogs.run(search)
    assert len(run.sent) == 1
    assert run.refs() == ["@r1156598"]
    run = discogs.run(roles)
    assert len(run.sent) == 1
    lines = run.stdout.splitlines()
    assert "Vocals: Gordon Haskell [@a253141], Jon Anderson [@a5083] (Ba)" in lines
    assert "Technician: Jon Anderson (2) [@a5084] (A1)" in lines  # someone else
    run = discogs.run(tracks)
    assert run.sent == []
    assert "  Lizard (22:24)\n    Ba. Prince Rupert Awakes (4:34)\n" in run.stdout


@recipe("G9", "works, costly")
def test_g9_versions_from_master_to_releases(discogs: World) -> None:
    search, masters, versions, tracks = commands("G9")
    run = discogs.run(search)
    assert len(run.sent) == 1
    assert run.row("@m3719")
    assert run.row("@m3755")
    run = discogs.run(masters)
    assert len(run.sent) == 2  # 1 per master
    first, second = run.stdout.split("@m3755 [master]")
    assert "Main release: @r847868" in first
    assert "  14. Hurt (4:39)" in first
    assert "Main release: @r805767" in second
    assert "  5. Hurt (Quiet) (5:08)" in second
    run = discogs.run(versions)
    assert paths(run.sent) == ["/masters/3719/versions"]  # the title is cached
    assert run.refs() == ["@r865067"]
    run = discogs.run(tracks)
    assert len(run.sent) == 1
    assert "  1-14. Hurt (6:13)" in run.stdout
    assert "  2-6. Hurt (Quiet) (5:08)" in run.stdout


@recipe("G10", "works, costly")
def test_g10_remixes_by_the_artist(discogs: World) -> None:
    discography, versions, roles, tracks = commands("G10")
    run = discogs.run(discography)
    assert len(run.sent) == 1 + pages(NIN_ROWS)
    assert run.row("@m53966").endswith("· Remix")
    assert "@m52597" not in run.stdout  # remixes of the artist: G11
    run = discogs.run(versions)
    assert len(run.sent) == 2
    assert run.refs() == ["@r97226"]
    run = discogs.run(roles)
    assert len(run.sent) == 1
    lines = run.stdout.splitlines()
    assert "Remix [Reproduced By]: Nine Inch Nails [@a3857] (1 to 4, 6)" in lines
    assert "Remix: Photek [@a417] (5)" in lines
    run = discogs.run(tracks)
    assert run.sent == []
    assert "by David Bowie [@a10263]" in run.stdout.splitlines()[0]
    assert "  6. I'm Afraid Of Americans (V6)" in run.stdout


@recipe("G11", "works, costly")
def test_g11_remixes_of_the_artist(discogs: World) -> None:
    search, release = commands("G11")
    run = discogs.run(search)
    assert len(run.sent) == 1
    assert run.refs() == ["@r4403"]
    run = discogs.run(release)
    assert len(run.sent) == 1
    lines = run.stdout.splitlines()
    assert "by Nine Inch Nails [@a3857]" in lines[0]
    assert "Notes: Exact credit roles are unspecified." in lines
    assert "  2. Closer (Precursor) (7:16)" in lines
    assert (
        "Remix: Trent Reznor [@a27457] (1), Coil [@a660] (2), "
        "Danny Hyde [@a62067] (2)" in lines
    )
    assert "Performer: Flood [@a20661] (9), Coil (2) [@a661] (5)" in lines


# tracks, what the reference says of artists and credits:


def test_a_joint_billing_answers_to_each_of_its_artists(discogs: World) -> None:
    for name in ("Queen", "David Bowie"):
        argv = ["search", "release", "--artist", name, "--format", "Single"]
        refs = discogs.run(argv).refs()
        assert "@r6393828" in refs
        assert "@r6395224" not in refs  # billed to an alias, under its own ref
    run = discogs.run(["get", "release", "@r6393828"])
    assert "by Queen [@a81013] & David Bowie [@a10263]" in run.stdout.splitlines()[0]


def test_an_unlinked_writer_has_a_position_but_no_ref(discogs: World) -> None:
    run = discogs.run(["get", "credits", "@r6393828"])
    assert "Written By: Queen/Bowie (A)" in run.stdout.splitlines()


def test_artist_identity_commands_find_the_link_between_two_aliases(
    discogs: World,
) -> None:
    text = (_SKILLS_DIR / "tracks/references/track-research.md").read_text("utf-8")
    section = text.split("\n## Artist Identity\n", 1)[1].split("\n## ", 1)[0]
    variation, details, links = (
        shlex.split(line, comments=True)[1:]
        for line in section.splitlines()
        if line.startswith("agent-discogs ")
    )
    # One text, two refs, as a variation or a plain query: the name printed on
    # a release does not tell which.
    for argv in (variation, ["search", "artist", "David Robert Jones"]):
        found = discogs.run(argv).stdout
        assert '@a1240431 "David Robert Jones"' in found
        assert '@a10263 "David Bowie"' in found
    printed = discogs.run(["search", "artist", "Davy Jones"]).stdout
    assert "@a1240431" in printed
    assert "@a10263" not in printed
    assert "David Robert Jones" not in discogs.run(details).stdout
    run = discogs.run(links)
    assert run.sent == []  # cached by the command before
    assert [alias["id"] for alias in run.json()["aliases"]] == [1240431]
    # The credit stays under the alias, whatever name the release prints.
    single = discogs.run(["get", "release", "@r6395224"]).stdout.splitlines()[0]
    assert "by David Robert Jones [@a1240431]" in single


def test_a_guest_without_positions_is_on_no_known_track(
    discogs: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    lizard = TRACK_RELEASES[1156598]
    guest = _by(5083, "Jon Anderson", "Vocals")
    credits_ = [*lizard["extraartists"], guest]
    monkeypatch.setitem(
        TRACK_RELEASES, 1156598, {**lizard, "extraartists": credits_, "tracklist": []}
    )
    line = "Vocals: Gordon Haskell [@a253141], Jon Anderson [@a5083]"
    argv = ["get", "credits", "@r1156598"]
    assert line in discogs.run(argv).stdout.splitlines()
    # The same line when a track credits him too: only --full keeps the track.
    monkeypatch.setitem(TRACK_RELEASES, 1156598, {**lizard, "extraartists": credits_})
    discogs.cold()
    assert line in discogs.run(argv).stdout.splitlines()
    tracks = discogs.run([*argv, "--json", "--full"]).json()["track_credits"]
    assert [
        track["position"]
        for track in tracks
        for credit in track["extra_artists"]
        if credit["id"] == 5083
    ] == ["Ba"]


def _error_codes(node: object) -> set[str]:
    """Every error code in a --json document, at any depth."""
    if isinstance(node, list):
        return set().union(*map(_error_codes, node))
    if not isinstance(node, dict):
        return set()
    codes = set().union(*map(_error_codes, node.values()))
    error = node.get("error")
    if isinstance(error, dict):
        codes.add(error["code"])
    return codes


def _misses(argv: list[str], result: Result) -> bool:
    """Whether `result` reports a cache miss where `argv` puts its errors: the
    JSON document or records, the blocks of several refs on stdout, else stderr."""
    if "--jsonl" in argv:
        records = [json.loads(line) for line in result.stdout.splitlines()]
        return {"cache_miss"} == set().union(*map(_error_codes, records))
    if "--json" in argv:
        return "cache_miss" in _error_codes(json.loads(result.stdout))
    several = sum(arg.startswith("@") for arg in argv) > 1
    stream = result.stdout if several else result.stderr
    return "✗ Not cached: GET " in stream


# Every recipe's commands, each under --cached: sent nothing, whether the cache
# misses (cache_miss) or holds every response (the same output as before; a
# scan the cap stopped reads on past the cached pages, cache hits being free,
# up to its first miss). `backup` refuses --cached, as test_cli_backup.py checks.
_RECIPE_COMMANDS = {
    shlex.join(argv): argv
    for task in TASKS
    if task.commands
    for argv in commands(task.id)
    if not {"--fresh", "backup"} & set(argv)
}


@pytest.mark.parametrize(
    "argv", list(_RECIPE_COMMANDS.values()), ids=list(_RECIPE_COMMANDS)
)
def test_cached_sends_nothing(
    discogs: World, monkeypatch: pytest.MonkeyPatch, argv: list[str]
) -> None:
    # The same draw each run, so a cached --random reads the pages it cached.
    monkeypatch.setattr(random, "sample", lambda population, k: list(population)[:k])
    miss, sent = discogs.cached(argv)
    assert sent == []
    assert miss.exit_code == 1
    assert _misses(argv, miss)
    stored = discogs.run(argv)
    hit, sent = discogs.cached(argv)
    assert sent == []
    capped = "stopped at --max-requests" in stored.stdout
    if capped or '"stop_reason":"max_requests"' in stored.stdout:
        assert hit.exit_code == 1
        assert _misses(argv, hit)
        return
    assert hit.exit_code == 0, hit.output
    # The continuation repeats --cached.
    assert hit.stdout.replace(" --cached ", " ") == stored.stdout


# A cache holding a command's first reads but not its later lookups: under
# --cached it still sends nothing, and reports each missing lookup.
@pytest.mark.parametrize(
    ("stored", "argv", "exit_code"),
    [
        # The wants are cached, not their Marketplace stats: rows marked ✗.
        (["get", "wantlist", "--limit", "100"], ["get", "wantlist", "--for-sale"], 1),
        # The versions are cached, not their stats: rows marked ✗.
        (
            ["get", "versions", "@m3719", "--json"],
            ["get", "versions", "@m3719", "--json", "--market"],
            1,
        ),
        # The release is cached, not its master: the year is marked ✗.
        (
            ["get", "release", "@r847868"],
            ["get", "release", "@r847868", "--master-year"],
            0,
        ),
        # The search is cached, not the collection --owned reads.
        (
            ["search", "release", "--barcode", "INTD-92346", "--json"],
            ["search", "release", "--barcode", "INTD-92346", "--json", "--owned"],
            1,
        ),
    ],
    ids=["for-sale", "market", "master-year", "owned"],
)
def test_cached_sends_nothing_for_a_lookup_not_cached(
    discogs: World, stored: list[str], argv: list[str], exit_code: int
) -> None:
    discogs.run(stored)
    result, sent = discogs.cached(argv)
    assert sent == []
    assert result.exit_code == exit_code, result.output
    if "--json" in argv:
        assert "cache_miss" in _error_codes(json.loads(result.stdout))
    else:
        assert "· ✗ Not cached: GET " in result.stdout
