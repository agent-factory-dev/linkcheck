"""Check a web link by requesting it."""

import string
from functools import cache
from http.client import HTTPException, InvalidURL, RemoteDisconnected
from importlib.metadata import version
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlsplit
from urllib.request import (
    HTTPDefaultErrorHandler,
    HTTPErrorProcessor,
    HTTPHandler,
    HTTPRedirectHandler,
    HTTPSHandler,
    OpenerDirector,
    ProxyHandler,
    Request,
    UnknownHandler,
)

# The answers to HEAD that say nothing about the page: the server does not support the method.
HEAD_NOT_SUPPORTED = (405, 501)
# urllib follows these. As a final answer, one means that the redirect could not be followed.
REDIRECTS = (301, 302, 303, 307, 308)


def web_problem(link: str, timeout: float) -> str | None:
    """Why the web link is broken, as a short text on one line, or None when it is not.

    `timeout` is how long each request may wait, in seconds.
    """
    try:
        # An address may hold any ASCII punctuation; with `%` in it, a `%20` stays as it is.
        address = quote(link, safe=string.punctuation)
        check_form(address)
        status, final_address = send("HEAD", address, timeout)
        if status in HEAD_NOT_SUPPORTED:
            # To the address that gave this answer, which is another one after a redirect.
            status, _ = send("GET", final_address, timeout)
    except (OSError, HTTPException, ValueError) as error:
        return describe(error)
    if status in REDIRECTS:
        return "redirect does not lead to a page"
    return str(status) if status >= 400 else None


def send(method: str, address: str, timeout: float) -> tuple[int, str]:
    """Send a request and follow redirects: the final status and the address that gave it."""
    headers = {"User-Agent": f"linkcheck/{version('linkcheck')}"}
    request = Request(address, headers=headers, method=method)
    try:
        with opener().open(request, timeout=timeout) as response:
            return response.status, response.url
    except HTTPError as error:
        with error:
            return error.code, error.url


def check_form(address: str) -> None:
    """Raise ValueError for a malformed host or port; urllib requests some of these anyway."""
    _ = urlsplit(address).port


def describe(error: Exception) -> str:
    """A short text on one line for an error that a request can raise."""
    if isinstance(error, HTTPException) and not isinstance(error, InvalidURL | RemoteDisconnected):
        # The text of these can be whatever the server sent.
        return "malformed answer"
    reason = error.reason if isinstance(error, URLError) else error
    if isinstance(reason, TimeoutError):
        # Its own text differs with the step that took too long, and can be empty.
        return "timed out"
    # `strerror` is the text of an OSError without its number.
    text = getattr(reason, "strerror", None) or str(reason) or type(reason).__name__
    return " ".join(text.split())


class RedirectHandler(HTTPRedirectHandler):
    """Follow a redirect with the method of the first request; Python 3.12 turns HEAD into GET."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        check_form(newurl)
        request = super().redirect_request(req, fp, code, msg, headers, newurl)
        if request is not None:
            request.method = req.get_method()
        return request


@cache
def opener() -> OpenerDirector:
    """Opens `http` and `https` only; the default one also follows a redirect to `ftp`."""
    director = OpenerDirector()
    for handler in (
        ProxyHandler,
        UnknownHandler,
        HTTPHandler,
        HTTPSHandler,
        HTTPDefaultErrorHandler,
        RedirectHandler,
        HTTPErrorProcessor,
    ):
        director.add_handler(handler())
    return director
