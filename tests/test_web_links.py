import io
import socket
import ssl
from email.message import Message
from http.client import BadStatusLine, RemoteDisconnected
from importlib.metadata import version
from urllib.error import URLError
from urllib.request import HTTPHandler, HTTPSHandler
from urllib.response import addinfourl

import pytest

from linkcheck.cli import main

PAGE = "https://example.com/page"


class Web:
    """Prepared answers by address, and the requests that were sent.

    An answer is a status, a status with the address to redirect to, or an error to raise. A dict
    gives one for each method. A request to any other address is a KeyError, which fails the test.
    """

    def __init__(self):
        self.answers = {}
        self.requests = []

    @property
    def sent(self):
        return [(request.get_method(), request.full_url) for request in self.requests]

    def open(self, handler, request):
        self.requests.append(request)
        answer = self.answers[request.full_url]
        if isinstance(answer, dict):
            answer = answer[request.get_method()]
        if isinstance(answer, Exception):
            raise answer
        status, location = answer if isinstance(answer, tuple) else (answer, None)
        headers = Message()
        if location is not None:
            headers["Location"] = location
        response = addinfourl(io.BytesIO(), headers, request.full_url, status)
        response.msg = "Reason"
        return response


@pytest.fixture
def web(monkeypatch):
    fake = Web()
    monkeypatch.setattr(HTTPHandler, "http_open", lambda *args: fake.open(*args))
    monkeypatch.setattr(HTTPSHandler, "https_open", lambda *args: fake.open(*args))
    return fake


@pytest.fixture
def check(tmp_path, monkeypatch, capsys):
    """Run linkcheck on a page.md with the text; return the exit code and what is printed."""
    monkeypatch.chdir(tmp_path)

    def run(text, *options):
        (tmp_path / "page.md").write_text(text, encoding="utf-8")
        status = main(["--quiet", *options, "page.md"])
        captured = capsys.readouterr()
        assert captured.err == ""
        return status, captured.out

    return run


@pytest.mark.parametrize("address", ["http://example.com/a", "https://example.com/a"])
def test_a_real_connection_attempt_fails_the_test(check, address):
    with pytest.raises(pytest.fail.Exception, match="network connection"):
        check(f"[a]({address})\n")


@pytest.mark.parametrize("status", [400, 404, 429, 500, 503, 999])
def test_a_link_answered_with_an_error_is_reported_with_the_status(web, check, status):
    web.answers = {"https://example.com/gone": status}

    assert check("[a](https://example.com/gone)\n") == (
        1,
        f"page.md:1: https://example.com/gone: {status}\n",
    )


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (URLError(socket.gaierror(8, "Name or service not known")), "Name or service not known"),
        (URLError(ConnectionRefusedError(61, "Connection refused")), "Connection refused"),
        (URLError(TimeoutError("timed out")), "timed out"),
        (TimeoutError("timed out"), "timed out"),
        (TimeoutError(), "timed out"),
        (TimeoutError(60, "Operation timed out"), "timed out"),
        (URLError(TimeoutError(60, "Operation timed out")), "timed out"),
        (OSError(), "OSError"),
        (
            URLError(ssl.SSLCertVerificationError(1, "certificate verify failed")),
            "certificate verify failed",
        ),
        # Not to be taken for a closed stdout, which ends linkcheck without a message.
        (BrokenPipeError(32, "Broken pipe"), "Broken pipe"),
        (RemoteDisconnected("Remote end closed connection"), "Remote end closed connection"),
        (BadStatusLine("\x1b[31mnot\nhttp"), "malformed answer"),
        (ValueError("two\nlines"), "two lines"),
    ],
)
def test_a_link_without_a_usable_answer_is_reported_with_a_reason(web, check, error, reason):
    web.answers = {PAGE: error}

    assert check(f"[a]({PAGE}) [b](b.md)\n") == (
        1,
        f"page.md:1: {PAGE}: {reason}\npage.md:1: b.md: file not found\n",
    )


# No `web` here: none of these may get as far as a request.
@pytest.mark.parametrize(
    "address",
    [
        "http://[::1",
        "http://",
        "http:page",
        "http://example.com:port/",
        "http://example.com:99999/",
        "http://a%20b.example/",
        "http://北京.example/",
    ],
)
def test_a_malformed_address_is_reported_with_a_reason(check, address):
    status, out = check(f"[a]({address})\n")

    assert status == 1
    assert out.startswith(f"page.md:1: {address}: ")
    assert out.removeprefix(f"page.md:1: {address}: ").strip()
    assert out.count("\n") == 1


@pytest.mark.parametrize("address", [PAGE, "http://example.com/page", "HTTPS://example.com/page"])
def test_a_link_answered_with_200_prints_nothing(web, check, address):
    web.answers = {address: 200}

    assert check(f"[a]({address})\n") == (0, "")
    assert web.sent == [("HEAD", address)]


@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
def test_a_redirect_that_ends_in_200_prints_nothing(web, check, status):
    web.answers = {"http://example.com/old": (status, PAGE), PAGE: 200}

    assert check("[a](http://example.com/old)\n") == (0, "")
    assert web.sent == [("HEAD", "http://example.com/old"), ("HEAD", PAGE)]


def test_a_redirect_that_ends_in_404_is_reported_with_the_address_of_the_link(web, check):
    web.answers = {"https://example.com/old": (301, "/gone"), "https://example.com/gone": 404}

    assert check("[a](https://example.com/old)\n") == (
        1,
        "page.md:1: https://example.com/old: 404\n",
    )


@pytest.mark.parametrize(
    ("location", "reason"),
    [
        (PAGE, "redirect does not lead to a page"),  # to itself, without end
        (None, "redirect does not lead to a page"),
        ("file:///etc/hosts", "redirect does not lead to a page"),
        ("ftp://example.com/file", "unknown url type: ftp"),
        ("http://[::1", "Invalid IPv6 URL"),
        ("http://example.com:99999/", "Port out of range 0-65535"),
    ],
)
def test_a_redirect_that_cannot_be_followed_is_reported(web, check, location, reason):
    web.answers = {PAGE: (302, location)}

    assert check(f"[a]({PAGE})\n") == (1, f"page.md:1: {PAGE}: {reason}\n")


@pytest.mark.parametrize("head", [405, 501])
@pytest.mark.parametrize(
    ("get", "expected"), [(200, (0, "")), (404, (1, f"page.md:1: {PAGE}: 404\n"))]
)
def test_a_get_decides_when_head_is_not_supported(web, check, head, get, expected):
    web.answers = {PAGE: {"HEAD": head, "GET": get}}

    assert check(f"[a]({PAGE})\n") == expected
    assert web.sent == [("HEAD", PAGE), ("GET", PAGE)]


@pytest.mark.parametrize("answer", [200, 403, 404, 500, 503, TimeoutError("timed out")])
def test_no_get_is_sent_after_any_other_answer_to_head(web, check, answer):
    web.answers = {PAGE: answer}

    check(f"[a]({PAGE})\n")

    assert web.sent == [("HEAD", PAGE)]


def test_after_a_redirect_the_get_goes_to_the_address_that_refused_head(web, check):
    old = "https://example.com/old"
    web.answers = {old: (301, PAGE), PAGE: {"HEAD": 405, "GET": 200}}

    assert check(f"[a]({old})\n") == (0, "")
    assert web.sent == [("HEAD", old), ("HEAD", PAGE), ("GET", PAGE)]


@pytest.mark.parametrize(
    ("options", "timeout"),
    [([], 10), (["--timeout", "3"], 3), (["--timeout", "0.5"], 0.5)],
)
def test_every_request_has_the_timeout_and_the_user_agent(web, check, options, timeout):
    web.answers = {
        "https://example.com/old": (301, PAGE),
        PAGE: {"HEAD": 405, "GET": 200},
    }

    check("[a](https://example.com/old)\n", *options)

    assert [request.get_method() for request in web.requests] == ["HEAD", "HEAD", "GET"]
    assert [request.timeout for request in web.requests] == [timeout] * 3
    agents = [request.get_header("User-agent") for request in web.requests]
    assert agents == [f"linkcheck/{version('linkcheck')}"] * 3


@pytest.mark.parametrize("error", [TimeoutError(), URLError(TimeoutError())])
@pytest.mark.parametrize("refused_head", [False, True])
def test_links_and_files_after_a_timeout_are_still_checked(
    web, tmp_path, monkeypatch, capsys, error, refused_head
):
    slow, gone = "https://example.com/slow", "https://example.com/gone"
    web.answers = {slow: {"HEAD": 405, "GET": error} if refused_head else error, gone: 404}
    monkeypatch.chdir(tmp_path)
    (tmp_path / "a.md").write_text(f"[a]({slow})\n[b]({gone})\n", encoding="utf-8")
    (tmp_path / "b.md").write_text(f"[c]({gone})\n", encoding="utf-8")

    assert main(["--timeout", "3", "a.md", "b.md"]) == 1

    captured = capsys.readouterr()
    assert captured.out == (
        f"a.md:1: {slow}: timed out\na.md:2: {gone}: 404\nb.md:1: {gone}: 404\n"
    )
    assert captured.err == "3 links checked, 3 broken\n"
    methods = ["HEAD", "GET"] if refused_head else ["HEAD"]
    assert web.sent == [*((method, slow) for method in methods), ("HEAD", gone)]


# The last one is a number, but more than a socket can wait.
@pytest.mark.parametrize("value", ["0", "-1", "soon", "nan", "inf", "", "1e300"])
def test_a_timeout_that_cannot_be_used_is_refused(web, capsys, value):
    with pytest.raises(SystemExit) as stop:
        main(["--timeout", value, "page.md"])

    assert stop.value.code == 2
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "error: argument --timeout: must be a number of seconds" in captured.err
    assert web.sent == []


def test_an_address_is_encoded_for_the_request_and_printed_as_written(web, check):
    web.answers = {"https://example.com/caf%C3%A9%20a?q=%C3%BC&r=[1]": 404}
    address = "https://example.com/café%20a?q=ü&r=[1]"

    assert check(f"[a]({address})\n") == (1, f"page.md:1: {address}: 404\n")


def test_a_bare_address_is_requested_with_its_character_references_decoded(web, check):
    web.answers = {"https://example.com/?a=1&b=2": 200}

    assert check("<https://example.com/?a=1&amp;b=2>\n") == (0, "")
    assert web.sent == [("HEAD", "https://example.com/?a=1&b=2")]


def test_broken_web_links_and_files_are_printed_in_the_order_of_the_page(web, check):
    web.answers = {"https://example.com/1": 404, "https://example.com/2": 200, PAGE: 500}

    assert check(
        f"[a](a.md) [1](https://example.com/1) [b](b.md) [2](https://example.com/2) [p]({PAGE})\n"
    ) == (
        1,
        "page.md:1: a.md: file not found\n"
        "page.md:1: https://example.com/1: 404\n"
        "page.md:1: b.md: file not found\n"
        f"page.md:1: {PAGE}: 500\n",
    )


def test_web_links_of_standard_input_are_checked(web, monkeypatch, capsys):
    web.answers = {PAGE: 404}
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(f"[a]({PAGE})\n".encode())))

    assert main(["-"]) == 1

    assert capsys.readouterr().out == f"-:1: {PAGE}: 404\n"


@pytest.fixture
def two_files(tmp_path, monkeypatch):
    """Write an a.md with two links and a b.md with one, to the addresses given."""
    monkeypatch.chdir(tmp_path)

    def write(first, second, third):
        (tmp_path / "a.md").write_text(f"[a]({first})\n\n[b]({second})\n", encoding="utf-8")
        (tmp_path / "b.md").write_text(f"[c]({third})\n", encoding="utf-8")

    return write


def test_an_address_in_three_places_of_two_files_is_requested_once(web, two_files, capsys):
    web.answers = {PAGE: 200}
    two_files(PAGE, PAGE, PAGE)

    assert main(["a.md", "b.md"]) == 0

    assert capsys.readouterr().out == ""
    assert web.sent == [("HEAD", PAGE)]


@pytest.mark.parametrize(
    ("answer", "reason", "methods"),
    [
        (404, "404", ["HEAD"]),
        ({"HEAD": 405, "GET": 404}, "404", ["HEAD", "GET"]),
        (TimeoutError(), "timed out", ["HEAD"]),
        (URLError(ConnectionRefusedError(61, "refused")), "refused", ["HEAD"]),
    ],
)
def test_a_broken_address_is_checked_once_and_reported_at_each_place(
    web, two_files, capsys, answer, reason, methods
):
    web.answers = {PAGE: answer}
    two_files(PAGE, PAGE, PAGE)

    assert main(["a.md", "b.md"]) == 1

    assert capsys.readouterr().out == (
        f"a.md:1: {PAGE}: {reason}\na.md:3: {PAGE}: {reason}\nb.md:1: {PAGE}: {reason}\n"
    )
    assert web.sent == [(method, PAGE) for method in methods]


def test_addresses_that_differ_after_the_hash_share_a_request(web, two_files, capsys):
    page = "https://example.com/a"
    web.answers = {page: 404}
    two_files(f"{page}#x", f"{page}#y", page)

    assert main(["a.md", "b.md"]) == 1

    assert capsys.readouterr().out == (
        f"a.md:1: {page}#x: 404\na.md:3: {page}#y: 404\nb.md:1: {page}: 404\n"
    )
    assert web.sent == [("HEAD", page)]


@pytest.mark.parametrize(
    "other",
    [
        "http://example.com/a?b=1&c=2",
        "https://EXAMPLE.com/a?b=1&c=2",
        "https://example.com/a/?b=1&c=2",
        "https://example.com/a?c=2&b=1",
    ],
)
def test_addresses_that_differ_before_the_hash_do_not_share_a_request(web, check, other):
    address = "https://example.com/a?b=1&c=2"
    web.answers = {address: 200, other: 404}

    assert check(f"[a]({address}) [b]({other})\n") == (1, f"page.md:1: {other}: 404\n")
    assert web.sent == [("HEAD", address), ("HEAD", other)]


def test_standard_input_and_files_share_a_request(web, two_files, monkeypatch, capsys):
    web.answers = {PAGE: 404}
    two_files("#top", "#top", PAGE)
    monkeypatch.setattr("sys.stdin", io.TextIOWrapper(io.BytesIO(f"[a]({PAGE})\n".encode())))

    assert main(["-", "b.md"]) == 1

    assert capsys.readouterr().out == f"-:1: {PAGE}: 404\nb.md:1: {PAGE}: 404\n"
    assert web.sent == [("HEAD", PAGE)]


def test_a_second_run_requests_the_address_again(web, check):
    text = f"[a]({PAGE}) [b]({PAGE})\n"
    web.answers = {PAGE: 404}
    assert check(text) == (1, f"page.md:1: {PAGE}: 404\n" * 2)

    web.answers = {PAGE: 200}
    assert check(text) == (0, "")

    assert web.sent == [("HEAD", PAGE)] * 2


# In the tests below `web` has no answers, so any request fails the test.


@pytest.mark.parametrize("address", [PAGE, "HTTPS://example.com/a", "http://[::1"])
def test_offline_skips_web_links_and_still_checks_files(web, check, address):
    text = f"[a]({address}) [b](missing.md)\n"

    assert check(text, "--offline") == (1, "page.md:1: missing.md: file not found\n")
    assert check(f"[a]({address})\n", "--offline") == (0, "")
    assert web.sent == []


@pytest.mark.parametrize(
    ("option", "expected"), [("--count", "page.md: 1\n"), ("--list", f"page.md:1: {PAGE}\n")]
)
def test_count_and_list_send_no_request(web, check, option, expected):
    assert check(f"[a]({PAGE})\n", option) == (0, expected)
    assert check(f"[a]({PAGE})\n", option, "--offline") == (0, expected)
    assert web.sent == []


def test_help_describes_the_web_check_and_offline(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--help"])

    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "web links that cannot be reached or answer with an error" in text
    offline = "make no web request: skip http and https links, still check files and headings"
    assert f"--offline {offline}" in text


def test_help_describes_the_timeout_and_its_default(capsys):
    with pytest.raises(SystemExit) as stop:
        main(["--help"])

    assert stop.value.code == 0
    text = " ".join(capsys.readouterr().out.split())
    assert "--timeout SECONDS how long to wait in each web request" in text
    assert "(default: 10)" in text
