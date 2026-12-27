"""The entities of Discogs as the tools publish them: the documents of `projections`,
which the CLI prints under `--json`, as schemas. A field added to a projection needs its
field here, or the answer that has it fails."""

from __future__ import annotations

from pydantic import Field

from agent_discogs.mcp_server.contract import Document, Fault


class ArtistRef(Document):
    ref: str | None = None
    name: str | None = None
    join: str | None = Field(None, description="What links it to the next artist.")


class LabelRef(Document):
    ref: str | None = None
    name: str | None = None
    catno: str | None = None


class Track(Document):
    """A track, or with `type` a heading or a work whose parts are `sub_tracks`."""

    pos: str | None = None
    title: str | None = None
    duration: str | None = None
    type: str | None = None
    artists: list[ArtistRef] | None = None
    sub_tracks: list[Track] | None = None


class Community(Document):
    """How many Discogs users have the release and want it, and their rating."""

    have: int | None = None
    want: int | None = None
    rating: float | None = None
    votes: int | None = None


class ForSale(Document):
    """Copies on the Marketplace. Discogs does not name the currency of `lowest`: it is
    the buyer currency of the user's account, or USD when the credentials name none."""

    for_sale: int | None = None
    lowest: float | None = None


class Market(Document):
    """A release's copies on the Marketplace now, whatever their condition and wherever
    they are. `lowest` is what the cheapest seller asks, not what anyone paid."""

    for_sale: int | None = Field(
        None,
        description="Copies for sale. When Discogs gives no count, market statistics "
        "and versions show 0, and price suggestions leave the field out.",
    )
    lowest: float | None = Field(
        None, description="Left out: no copy for sale, or Discogs gave no price."
    )
    currency: str | None = Field(None, description="Of `lowest`.")
    blocked: bool | None = Field(
        None,
        description="True: Discogs does not allow the release to be sold. No other "
        "field says why there is no copy for sale.",
    )


class Credit(Document):
    ref: str | None = None
    name: str | None = None
    tracks: str | None = Field(
        None,
        description="The tracks it is for. Left out: not known, or not limited.",
    )


class Identifier(Document):
    type: str | None = None
    value: str | None = None
    description: str | None = None


class Company(Document):
    role: str | None = None
    ref: str | None = None
    name: str | None = None
    catno: str | None = None


class Image(Document):
    """An image, as a link: the server never fetches it."""

    type: str | None = None
    uri: str | None = Field(None, description="The full size. Left out: not sent.")
    width: int | None = None
    height: int | None = None


class Release(Document):
    """A release. A field Discogs has no value for is left out, and so is one that was
    not asked for: those after `tracklist`, with `include`, and `master_year`."""

    ref: str
    title: str | None = None
    url: str | None = None
    artists: list[ArtistRef] | None = None
    year: int | None = None
    released: str | None = Field(None, description="YYYY, YYYY-MM or YYYY-MM-DD.")
    added: str | None = Field(None, description="When it was added to Discogs.")
    country: str | None = None
    labels: list[LabelRef] | None = None
    formats: str | None = None
    genres: list[str] | None = None
    styles: list[str] | None = None
    master: str | None = Field(None, description="The ref of its master.")
    master_year: int | None = Field(
        None,
        description="With `master_year`: the year of its master. Left out when it has "
        "no master, or Discogs does not know the year.",
    )
    master_year_error: Fault | None = Field(
        None,
        description="With `master_year`: why its master was not read. The rest of the "
        "release is whole.",
    )
    community: Community | None = None
    market: ForSale | None = None
    tracklist: list[Track] | None = None
    notes: str | None = None
    credits: dict[str, list[Credit]] | None = Field(None, description="By role.")
    identifiers: list[Identifier] | None = Field(
        None, description="Barcodes, matrix numbers and the like."
    )
    companies: list[Company] | None = None
    images: list[Image] | None = Field(
        None, description="Links to the images, in Discogs' order."
    )


class Master(Document):
    """A master, which stands for all versions of a release. A field Discogs has no
    value for is left out."""

    ref: str
    title: str | None = None
    url: str | None = None
    artists: list[ArtistRef] | None = None
    year: int | None = None
    genres: list[str] | None = None
    styles: list[str] | None = None
    main_release: str | None = Field(None, description="The ref of its main release.")
    market: ForSale | None = None
    tracklist: list[Track] | None = None


class NamedRef(Document):
    ref: str | None = None
    name: str | None = None


class Artist(Document):
    """An artist or a group. A field Discogs has no value for is left out."""

    ref: str
    name: str | None = None
    url: str | None = None
    profile: str | None = None
    urls: str | None = Field(None, description="The domains of its sites.")
    members: list[NamedRef] | None = Field(
        None, description="Members of the group, those of unknown status included."
    )
    former: list[NamedRef] | None = Field(None, description="Former members.")


class Label(Document):
    """A label or a company. A field Discogs has no value for is left out."""

    ref: str
    name: str | None = None
    url: str | None = None
    profile: str | None = None
    urls: str | None = Field(None, description="The domains of its sites.")
    parent: NamedRef | None = None
    sub_labels: list[NamedRef] | None = None
