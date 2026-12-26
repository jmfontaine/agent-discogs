"""Reading one artist, label, master or list, and the user's own lists.

Operations like `releases.read_release()`: each returns the SDK's data already
read, so showing it sends nothing, and raises what fails it. The credits,
identifiers and tracklist of a release are fields of the release itself."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

from agent_discogs import account
from agent_discogs.pagination import DEFAULT_LIMIT, PageResult, fetch_page, paging_error

if TYPE_CHECKING:
    from agent_discogs.client import Invocation


def _read(proxy: Any) -> Any:
    """`proxy`, read: the SDK sends its request when a field is first read."""
    _ = proxy.id
    return proxy


def read_artist(invocation: Invocation, artist_id: int) -> Any:
    """The artist: one request."""
    return _read(invocation.client().artists.get(artist_id))


def read_label(invocation: Invocation, label_id: int) -> Any:
    """The label: one request."""
    return _read(invocation.client().labels.get(label_id))


def read_list(invocation: Invocation, list_id: int) -> Any:
    """The list with every item in it: one request. Someone else's private
    list is a 404 or a 403, as Discogs answers it."""
    return _read(invocation.client().lists.get(list_id))


def read_lists(
    invocation: Invocation, *, page: int = 1, limit: int = DEFAULT_LIMIT
) -> PageResult:
    """One page of the lists of the user behind the credentials, private ones
    included: the username, once per invocation, then the page. Credentials
    that name no user, and a `page` or `limit` out of range, are rejected
    before any request."""
    bad_paging = paging_error(limit, page)
    if bad_paging:
        raise ValueError(bad_paging)
    account.connect(invocation, "lists")
    user = account.user(invocation)
    return fetch_page(user.lists.list, page=page, per_page=limit)


def read_master(invocation: Invocation, master_id: int) -> Any:
    """The master: one request."""
    return _read(invocation.client().masters.get(master_id))
