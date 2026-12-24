"""The synthetic Discogs both paths of the benchmark read.

Every name, number and image is invented: no Discogs record is copied. Bodies
have the fields and nesting of the Discogs API reference, and the counts in
`README.md` ("Synthetic data") say how many of each a body holds and why.
Everything is a pure function of the constants below and of SHA-256, so the
same request always gets the same bytes, on any system and Python version.
"""

from __future__ import annotations

import base64
import hashlib
import json
from collections.abc import Sequence
from typing import Any, TypeVar
from urllib.parse import urlencode

API = "https://api.discogs.com"
SITE = "https://www.discogs.com"

Body = dict[str, Any]
T = TypeVar("T")


class UnknownRequestError(LookupError):
    """A request this world has no answer for: the benchmark fails on it."""


def _number(*key: object) -> int:
    digest = hashlib.sha256("/".join(map(str, key)).encode()).digest()
    return int.from_bytes(digest[:8])


def _pick(options: Sequence[T], *key: object) -> T:
    return options[_number(*key) % len(options)]


# The catalogue.

ARTIST_ID = 90200001
ARTIST = "The Paper Observatory"
MASTER_ID = 90300001
ALBUM = "Harbour Signals"
LABEL = (90400001, "Tidewater Recordings")

TRACKS = (
    ("1", "Low Water", "4:12"),
    ("2", "The Lamp Room", "3:47"),
    ("3", "Harbour Signals", "5:31"),
    ("4", "Salt On Glass", "4:05"),
    ("5", "Eleven Buoys", "2:58"),
    ("6", "Night Ferry", "6:20"),
    ("7", "Paper Charts", "3:39"),
    ("8", "Slack Tide", "4:44"),
    ("9", "Undertow (Reprise)", "1:52"),
    ("10", "Breakwater", "5:03"),
    ("11", "Leave The Light On", ""),
)
PEOPLE = (
    (90210001, "Ines Calloway"),
    (90210002, "Tobias Wren"),
    (90210003, "Marguerite Oduya"),
    (90210004, "Sven Aldertree"),
    (90210005, "Kenji Morisato"),
    (90210006, "Haruka Tsukino"),
)
COMPANIES = (
    (90410001, "Fathom Studios", "23", "Recorded At"),
    (90410002, "Quayside Mastering", "29", "Mastered At"),
    (90410003, "Meridian Pressing Ltd.", "17", "Pressed By"),
    (90410004, "Longshore Distribution", "9", "Distributed By"),
    (90410005, "Tidewater Recordings Ltd.", "13", "Phonographic Copyright (p)"),
)
NOTES = (
    "Recorded at Fathom Studios between January and March 1994.\r\n\r\n"
    "Comes in a standard jewel case with an eight-page booklet.\r\n"
    "Made in England. Track 11 has no printed duration."
)

# Every edition of the album is a release: `EDITIONS` rows of a search for it
# and of its master's versions. Edition 0 is the one the lookups ask about.
EDITIONS = 137
UNOFFICIAL = (11, 29, 48, 63, 90, 104, 118, 131)
UNDATED = (37, 112)  # Discogs leaves out the year of these
JAPANESE_VINYL = (22, 71, 126)
# Edition: who cut the lacquer of that Japanese pressing.
CUTTERS = {22: PEOPLE[4], 71: PEOPLE[5], 126: PEOPLE[4]}

_COUNTRIES = (
    *("UK", "UK", "US", "US", "Germany", "France", "Netherlands"),
    *("Europe", "Italy", "Canada", "Australia", "Japan"),
)
_LABELS = (
    LABEL,
    (90400002, "Northlight"),
    (90400003, "Gull & Anchor"),
    (90400004, "Petrel Records"),
)
_FORMATS = (
    ("CD", ("Album",)),
    ("CD", ("Album", "Reissue")),
    ("CD", ("Album", "Reissue", "Remastered")),
    ("Vinyl", ("LP", "Album")),
    ("Vinyl", ("LP", "Album", "Reissue")),
    ("Cassette", ("Album",)),
)


def edition_id(n: int) -> int:
    return 90000001 + n * 7919


def edition(n: int) -> Body:
    """What sets edition `n` apart, before any endpoint gives it a shape."""
    label = _pick(_LABELS, "label", n)
    form, details = _pick(_FORMATS, "format", n)
    country = _pick(_COUNTRIES, "country", n)
    if country == "Japan" and form == "Vinyl":
        form, details = "CD", ("Album",)
    if n in JAPANESE_VINYL:
        country, form, details = "Japan", "Vinyl", ("LP", "Album")
    year = 1994 + _number("year", n) % 30
    prefix = "".join(word[0] for word in label[1].split() if word[0].isalpha())
    catno = f"{prefix} {_number('catno', n) % 9000 + 1000}"
    if n == 0:
        label, country, year, catno = LABEL, "UK", 1994, "TIDE 014CD"
        form, details = "CD", ("Album",)
    if n in UNOFFICIAL:
        details = (*details, "Unofficial Release")
    return {
        "id": edition_id(n),
        "label": label,
        "country": country,
        "year": None if n in UNDATED else year,
        "catno": catno,
        "format": form,
        "details": details,
        "have": 40 + _number("have", n) % 2000,
        "want": 15 + _number("want", n) % 900,
    }


# The masters a search for the album lists: the album, then two others whose
# titles contain its own. The last number is the edition whose fields they show.
_MASTERS = (
    (MASTER_ID, ALBUM, "1994", 0),
    (90300117, f"{ALBUM} Remixed", "1996", 1),
    (90300248, f"{ALBUM} / Night Ferry", "1995", 2),
)
# The row of each in the artist's discography.
_MASTER_ROWS = {11: _MASTERS[0], 12: _MASTERS[2], 15: _MASTERS[1]}

# The artist's discography, in the order of `sort=year`.
WORKS = 64
_ADJECTIVES = ("Quiet", "Copper", "Distant", "Folded", "Northern", "Hollow", "Second")
_NOUNS = ("Tides", "Lanterns", "Meridian", "Weather", "Atlas", "Rooms", "Semaphore")
_ROLES = ("Main", "Main", "Main", "Appearance", "TrackAppearance")


def work(n: int) -> Body:
    """Row `n` of the discography. Its id identifies it: two rows may share a
    title and a year."""
    kind = "master" if _number("kind", n) % 5 < 2 else "release"  # noqa: PLR2004
    role = "Main" if kind == "master" else _pick(_ROLES, "role", n)
    title = f"{_pick(_ADJECTIVES, 'adjective', n)} {_pick(_NOUNS, 'noun', n)}"
    row = {
        "id": (90310001 if kind == "master" else 91000001) + n * 613,
        "type": kind,
        "title": f"{title} {n // 7 + 1}" if n % 4 == 0 else title,
        "year": 1989 + n // 2,
        "role": role,
        "format": _pick(("CD, Album", 'Vinyl, 12"', "CD, Single, Promo"), "work", n),
        "label": _pick(_LABELS, "work label", n)[1],
        "artist": ARTIST if role == "Main" else "Various",
        "main_release": 91000001 + n * 613,
    }
    if n in _MASTER_ROWS:
        master_id, title, year, _ = _MASTER_ROWS[n]
        own = {"id": master_id, "type": "master", "title": title, "year": int(year)}
        row |= {**own, "role": "Main", "artist": ARTIST}
    if row["id"] == MASTER_ID:
        row["main_release"] = edition_id(0)
    return row


# The shapes Discogs gives them.


def _image_url(kind: str, entity_id: int, n: int, size: tuple[int, int, int]) -> str:
    """An image URL as `i.discogs.com` signs them: a 43-character signature,
    the size, and the storage path in base64, a slash every 16 characters."""
    width, height, quality = size
    digest = hashlib.sha256(f"{kind}{entity_id}/{n}/{size}".encode()).digest()
    signature = base64.urlsafe_b64encode(digest).decode().rstrip("=")
    stamp = 1100000000 + _number("image", kind, entity_id, n) % 600000000
    path = f"s3://discogs-database-images/{kind}-{entity_id}-{stamp}-{stamp % 9973}"
    encoded = base64.urlsafe_b64encode(f"{path}.jpeg".encode()).decode().rstrip("=")
    chunks = "/".join(encoded[i : i + 16] for i in range(0, len(encoded), 16))
    box = f"rs:fit/g:sm/q:{quality}/h:{height}/w:{width}"
    return f"https://i.discogs.com/{signature}/{box}/{chunks}.jpeg"


def _thumb(kind: str, entity_id: int) -> str:
    return _image_url(kind, entity_id, 0, (150, 150, 40))


def _images(kind: str, entity_id: int) -> list[Body]:
    images = []
    for n, role in enumerate(("primary", "secondary")):
        url = _image_url(kind, entity_id, n, (600, 594, 90))
        images.append(
            {
                "type": role,
                "uri": url,
                "resource_url": url,
                "uri150": _image_url(kind, entity_id, n, (150, 150, 40)),
                "width": 600,
                "height": 594,
            }
        )
    return images


def _credit(person: tuple[int, str], role: str = "", tracks: str = "") -> Body:
    return {
        "name": person[1],
        "anv": "",
        "join": "",
        "role": role,
        "tracks": tracks,
        "id": person[0],
        "resource_url": f"{API}/artists/{person[0]}",
    }


def _label(label: tuple[int, str], catno: str, kind: str, **more: str) -> Body:
    return {
        "name": label[1],
        "catno": catno,
        "entity_type": kind,
        **more,
        "id": label[0],
        "resource_url": f"{API}/labels/{label[0]}",
    }


def _tracklist() -> list[Body]:
    rows: list[Body] = [
        {"position": position, "type_": "track", "title": title, "duration": duration}
        for position, title, duration in TRACKS
    ]
    rows[5]["extraartists"] = [_credit(PEOPLE[2], "Cello")]
    return rows


def _videos() -> list[Body]:
    title = f"{ARTIST} - {ALBUM}"
    code = base64.urlsafe_b64encode(hashlib.sha256(title.encode()).digest())
    return [
        {
            "uri": f"https://www.youtube.com/watch?v={code.decode()[:11]}",
            "title": title,
            "description": f"{title} (Tidewater Recordings, 1994, UK)",
            "duration": 331,
            "embed": True,
        }
    ]


def _slug(text: str) -> str:
    return text.replace(" ", "-")


def _user(name: str) -> Body:
    return {"username": name, "resource_url": f"{API}/users/{name}"}


def _release(n: int) -> Body:
    row = edition(n)
    release_id = row["id"]
    cutter = CUTTERS.get(n, PEOPLE[3])
    cut = "Lacquer Cut By" if row["format"] == "Vinyl" else "Mastered By"
    barcode = str(5000000000000 + _number("barcode", n) % 999999999999)
    matrix = f"{row['catno'].replace(' ', '')} {n % 9 + 1}"
    year = "" if row["year"] is None else str(row["year"])
    lowest = market(n)["lowest_price"]
    return {
        "id": release_id,
        "status": "Accepted",
        "year": row["year"] or 0,
        "resource_url": f"{API}/releases/{release_id}",
        "uri": f"{SITE}/release/{release_id}-{_slug(ARTIST)}-{_slug(ALBUM)}",
        "artists": [_credit((ARTIST_ID, ARTIST))],
        "labels": [_label(row["label"], row["catno"], "1")],
        "series": [],
        "companies": [
            _label((company_id, name), "", kind, entity_type_name=role)
            for company_id, name, kind, role in COMPANIES
        ],
        "formats": [
            {
                "name": row["format"],
                "qty": "1",
                "descriptions": list(row["details"]),
            }
        ],
        "data_quality": "Correct",
        "community": {
            "have": row["have"],
            "want": row["want"],
            "rating": {"count": 87, "average": 4.31},
            "submitter": _user("quayside_ledger"),
            "contributors": [_user("quayside_ledger"), _user("tidetable77")],
            "data_quality": "Correct",
            "status": "Accepted",
        },
        "format_quantity": 1,
        "date_added": "2004-06-11T05:42:19-07:00",
        "date_changed": "2023-09-02T13:08:51-07:00",
        "num_for_sale": market(n)["num_for_sale"],
        "lowest_price": lowest["value"],
        "master_id": MASTER_ID,
        "master_url": f"{API}/masters/{MASTER_ID}",
        "title": ALBUM,
        "country": row["country"],
        "released": year,
        "released_formatted": year,
        "notes": NOTES,
        "identifiers": [
            {"type": "Barcode", "value": barcode, "description": "Scanned"},
            {
                "type": "Barcode",
                "value": f"{barcode[0]} {barcode[1:7]} {barcode[7:]}",
                "description": "Text",
            },
            {
                "type": "Matrix / Runout",
                "value": f"{matrix} MERIDIAN 1:1",
                "description": "Variant 1",
            },
            {
                "type": "Matrix / Runout",
                "value": f"{matrix} MERIDIAN 2:1",
                "description": "Variant 2",
            },
            {"type": "Label Code", "value": "LC 90417"},
        ],
        "videos": _videos(),
        "genres": ["Electronic"],
        "styles": ["Ambient", "Downtempo"],
        "tracklist": _tracklist(),
        "extraartists": [
            _credit(PEOPLE[0], "Written-By"),
            _credit(PEOPLE[1], "Producer"),
            _credit(cutter, cut),
            _credit(PEOPLE[2], "Artwork"),
        ],
        "images": _images("R", release_id),
        "thumb": _thumb("R", release_id),
        "estimated_weight": 85,
    }


def market(n: int) -> Body:
    """`/marketplace/stats/{id}` of edition `n`, priced in euros."""
    return {
        "lowest_price": {
            "currency": "EUR",
            "value": 6.5 + _number("price", n) % 400 / 20,
        },
        "num_for_sale": 3 + _number("for sale", n) % 60,
        "blocked_from_sale": False,
    }


def _master() -> Body:
    return {
        "id": MASTER_ID,
        "main_release": edition_id(0),
        "main_release_url": f"{API}/releases/{edition_id(0)}",
        "resource_url": f"{API}/masters/{MASTER_ID}",
        "uri": f"{SITE}/master/{MASTER_ID}-{_slug(ARTIST)}-{_slug(ALBUM)}",
        "versions_url": f"{API}/masters/{MASTER_ID}/versions",
        "num_for_sale": 412,
        "lowest_price": 3.95,
        "images": _images("R", edition_id(0)),
        "genres": ["Electronic"],
        "styles": ["Ambient", "Downtempo"],
        "year": 1994,
        "tracklist": _tracklist(),
        "artists": [_credit((ARTIST_ID, ARTIST))],
        "title": ALBUM,
        "data_quality": "Correct",
        "videos": _videos(),
    }


def _artist() -> Body:
    return {
        "name": ARTIST,
        "id": ARTIST_ID,
        "resource_url": f"{API}/artists/{ARTIST_ID}",
        "uri": f"{SITE}/artist/{ARTIST_ID}-{_slug(ARTIST)}",
        "releases_url": f"{API}/artists/{ARTIST_ID}/releases",
        "images": _images("A", ARTIST_ID),
        "profile": (
            "Ambient and downtempo group formed in Whitstable, England in 1988 by "
            "[a=Ines Calloway] and [a=Tobias Wren]. Known for long-form pieces built "
            "from tide-gauge recordings, and for releasing most of their work on "
            "their own [l=Tidewater Recordings]."
        ),
        "urls": [
            "https://paper-observatory.example/",
            "https://paper-observatory.example/discography",
        ],
        "namevariations": ["Paper Observatory"],
        "members": [
            {
                "id": person_id,
                "name": name,
                "resource_url": f"{API}/artists/{person_id}",
                "active": True,
            }
            for person_id, name in PEOPLE[:3]
        ],
        "data_quality": "Needs Vote",
    }


def _search_release(n: int) -> Body:
    row = edition(n)
    url = f"/release/{row['id']}-{_slug(ARTIST)}-{_slug(ALBUM)}"
    dated = {} if row["year"] is None else {"year": str(row["year"])}
    return {
        "country": row["country"],
        **dated,
        "format": [row["format"], *row["details"]],
        "label": [row["label"][1], COMPANIES[2][1], COMPANIES[3][1]],
        "type": "release",
        "genre": ["Electronic"],
        "style": ["Ambient", "Downtempo"],
        "id": row["id"],
        "barcode": [str(5000000000000 + _number("barcode", n) % 999999999999)],
        "master_id": MASTER_ID,
        "master_url": f"{API}/masters/{MASTER_ID}",
        "uri": url,
        "catno": row["catno"],
        "title": f"{ARTIST} - {ALBUM}",
        "thumb": _thumb("R", row["id"]),
        "cover_image": _image_url("R", row["id"], 0, (600, 594, 90)),
        "resource_url": f"{API}/releases/{row['id']}",
        "community": {"want": row["want"], "have": row["have"]},
    }


def _search_master(n: int) -> Body:
    master_id, title, year, sample = _MASTERS[n]
    return {
        **_search_release(sample),
        "country": "UK",
        "year": year,
        "type": "master",
        "id": master_id,
        "master_id": master_id,
        "master_url": f"{API}/masters/{master_id}",
        "uri": f"/master/{master_id}-{_slug(ARTIST)}-{_slug(title)}",
        "title": f"{ARTIST} - {title}",
        "resource_url": f"{API}/masters/{master_id}",
    }


def _version(n: int) -> Body:
    row = edition(n)
    counts = {"in_collection": row["have"], "in_wantlist": row["want"]}
    return {
        "id": row["id"],
        "label": row["label"][1],
        "country": row["country"],
        "title": ALBUM,
        "major_formats": [row["format"]],
        "format": ", ".join(row["details"]),
        "catno": row["catno"],
        "released": "" if row["year"] is None else str(row["year"]),
        "status": "Accepted",
        "resource_url": f"{API}/releases/{row['id']}",
        "thumb": _thumb("R", row["id"]),
        "stats": {
            "community": counts,
            "user": {"in_collection": 0, "in_wantlist": 0},
        },
    }


def _artist_release(n: int) -> Body:
    row = work(n)
    entity = f"{row['type']}s/{row['id']}"
    own = (
        {"main_release": row["main_release"]}
        if row["type"] == "master"
        else {"status": "Accepted", "format": row["format"], "label": row["label"]}
    )
    community = {
        "in_collection": 20 + _number("work have", n) % 1500,
        "in_wantlist": 5 + _number("work want", n) % 700,
    }
    return {
        "id": row["id"],
        "title": row["title"],
        "type": row["type"],
        **own,
        "artist": row["artist"],
        "role": row["role"],
        "resource_url": f"{API}/{entity}",
        "year": row["year"],
        "thumb": _thumb("R", row["id"]),
        "stats": {
            "community": community,
            "user": {"in_collection": 0, "in_wantlist": 0},
        },
    }


def _page(path: str, params: dict[str, str], key: str, rows: list[Body]) -> Body:
    msg = f"no such page of {path}: {params}"
    try:
        page, per_page = int(params.get("page", "1")), int(params.get("per_page", "50"))
    except ValueError:
        raise UnknownRequestError(msg) from None
    if not 1 <= per_page <= _MAX_PER_PAGE:
        raise UnknownRequestError(msg)
    pages = max(1, -(-len(rows) // per_page))
    if not 1 <= page <= pages:
        raise UnknownRequestError(msg)

    def url(number: int) -> str:
        query = {**params, "per_page": str(per_page), "page": str(number)}
        return f"{API}{path}?{urlencode(query)}"

    urls = {}
    if page > 1:
        urls |= {"first": url(1), "prev": url(page - 1)}
    if page < pages:
        urls |= {"last": url(pages), "next": url(page + 1)}
    return {
        "pagination": {
            "page": page,
            "pages": pages,
            "per_page": per_page,
            "items": len(rows),
            "urls": urls,
        },
        key: rows[(page - 1) * per_page : page * per_page],
    }


_PAGING = {"page", "per_page"}
_ALBUM_SEARCH = {"q": ALBUM, "artist": ARTIST}
_MAX_PER_PAGE = 100  # as Discogs


def _filters(params: dict[str, str]) -> dict[str, str]:
    return {name: value for name, value in params.items() if name not in _PAGING}


def respond(path: str, params: dict[str, str]) -> Body:
    """The body of `GET path?params`; any request but those below, or with a
    parameter this world would ignore, raises `UnknownRequestError`."""
    filters = _filters(params)
    if path == "/database/search":
        rows = {
            "release": [_search_release(n) for n in range(EDITIONS)],
            "master": [_search_master(n) for n in range(len(_MASTERS))],
        }.get(filters.pop("type", ""))
        if rows is not None and filters == _ALBUM_SEARCH:
            return _page(path, params, "results", rows)
    elif path == f"/masters/{MASTER_ID}/versions":
        if filters == {"country": "Japan", "format": "Vinyl"}:
            rows = [_version(n) for n in JAPANESE_VINYL]
            return _page(path, params, "versions", rows)
    elif path == f"/artists/{ARTIST_ID}/releases":
        if filters in ({"sort": "year"}, {"sort": "year", "sort_order": "asc"}):
            rows = [_artist_release(n) for n in range(WORKS)]
            return _page(path, params, "releases", rows)
    elif path == f"/marketplace/stats/{edition_id(0)}":
        if params == {"curr_abbr": "EUR"}:
            return market(0)
    elif not params:
        entities = {
            f"/artists/{ARTIST_ID}": _artist,
            f"/masters/{MASTER_ID}": _master,
            **{
                f"/releases/{edition_id(n)}": lambda n=n: _release(n)
                for n in (0, *JAPANESE_VINYL)
            },
        }
        if path in entities:
            return entities[path]()
    msg = f"no fixture answers GET {path} with {params}"
    raise UnknownRequestError(msg)


def encode(body: Body) -> str:
    """The body as sent: compact JSON, accented letters literal. Any spacing
    or `\\uXXXX` escape Discogs adds would only make its bodies longer."""
    return json.dumps(body, ensure_ascii=False, separators=(",", ":"))
