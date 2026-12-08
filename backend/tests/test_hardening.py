"""Guards for the CodeQL findings on the 2.0 PR: slow regexes, static paths, and page fetching."""

import socket
import time

import pytest

from app.main import static_file
from app.services import web_import
from app.services.grocery import ingredient_key
from app.services.recipe_markdown import parse_markdown
from app.services.recipes import _minutes


def _fast(fn, *args, limit=0.5):
    start = time.perf_counter()
    fn(*args)
    assert time.perf_counter() - start < limit


def test_meta_line_is_linear_on_long_input():
    for line in ("**Servings:**" + " " * 20_000, "**Servings:** | **Prep:**" + " " * 20_000):
        _fast(parse_markdown, f"## 🍲 Soup\n\n{line}\n\n### Ingredients\n")


def test_meta_line_still_parses():
    doc = parse_markdown("## 🍲 Soup\n**Servings:** 4 | **Prep:** 10 min | **Cook:** 1 hr | low\n")
    assert (doc.servings_text, doc.prep_text, doc.cook_text) == ("4", "10 min", "1 hr | low")
    assert parse_markdown("## Soup\n**Servings:** 4 | **Cook:** 1 hr\n").servings_text is None


@pytest.mark.parametrize("text", ["(" * 50_000, "," * 50_000, " " * 50_000 + "x", "9" * 50_000])
def test_keys_and_times_are_fast_on_hostile_input(text):
    _fast(ingredient_key, text)
    _fast(_minutes, text)


@pytest.mark.parametrize(
    ("text", "minutes"),
    [
        ("10 min", 10),
        ("45 minutes", 45),
        ("1 hr 10 min", 60),
        ("1.5 hours", 90),
        ("2 hrs", 120),
        ("4 h", 240),
        ("25–30 min", 25),
        ("1 - 2 hours", 60),
        ("2 to 3 hrs", 180),
        ("15 min (stovetop)", 15),
        ("overnight", None),
        ("4 hard-boiled eggs", None),
        ("30", None),
        ("", None),
        (None, None),
    ],
)
def test_minutes_reads_times_the_way_the_regex_did(text, minutes):
    assert _minutes(text) == minutes


def test_api_key_hashes_are_salted_and_verify():
    from app.core import security as sec

    raw = "ckb_" + "x" * 43
    stored = sec.hash_api_key(raw)
    assert stored.startswith(f"${sec.API_KEY_HASH_SCHEME}${sec.API_KEY_HASH_ITERATIONS}$")
    assert len(stored) <= 128  # the column width
    assert stored != sec.hash_api_key(raw)  # a fresh salt each time
    assert sec.verify_api_key(raw, stored) == (True, False)
    assert sec.verify_api_key(raw[:-1] + "y", stored) == (False, False)
    assert sec.verify_api_key(raw, "$pbkdf2-sha256$oops") == (False, False)
    assert sec.verify_api_key(raw, "$pbkdf2-sha256$abc$def$ghi") == (False, False)
    # Rows from before the salted scheme still verify and ask to be rewritten.
    legacy = sec._legacy_api_key_hash(raw)
    assert sec.verify_api_key(raw, legacy) == (True, True)
    assert sec.verify_api_key(raw[:-1] + "y", legacy) == (False, True)


def test_password_hash_round_trip():
    from app.core import security as sec

    stored = sec.hash_password("correct horse battery staple")
    assert stored.startswith("$2b$")
    assert stored != sec.hash_password("correct horse battery staple")  # a fresh salt each time
    assert sec.verify_password("correct horse battery staple", stored)
    assert not sec.verify_password("correct horse battery stapler", stored)
    assert not sec.verify_password("", stored)
    assert not sec.verify_password("correct horse battery staple", "")
    assert not sec.verify_password("correct horse battery staple", "$2b$12$not-a-hash")


def test_older_bcrypt_hashes_still_verify():
    from app.core import security as sec

    # The crypt_blowfish "$2a$" test vector, the form passlib and older libraries stored.
    stored = "$2a$05$CCCCCCCCCCCCCCCCCCCCC.E5YPO9kmyuRGyh0XouQYb4YMJKvyOeW"
    assert sec.verify_password("U*U", stored)
    assert not sec.verify_password("U*U*", stored)


def test_passwords_over_bcrypts_limit():
    from app.config import BCRYPT_MAX_PASSWORD_BYTES, Settings
    from app.core import security as sec

    at_limit = "é" * (BCRYPT_MAX_PASSWORD_BYTES // 2)  # 2 bytes each
    assert sec.verify_password(at_limit, sec.hash_password(at_limit))
    too_long = at_limit + "x"
    with pytest.raises(ValueError, match="longer than 72 bytes"):
        sec.hash_password(too_long)
    # Checking one is a plain non-match, not an error.
    assert not sec.verify_password(too_long, sec.hash_password(at_limit))
    with pytest.raises(ValueError, match="at most 72 bytes"):
        Settings(TEST_USER_PASSWORD=too_long)


def test_ingredient_key_unchanged_for_real_names():
    assert ingredient_key("*optional* – cayenne") == "cayenne"
    assert ingredient_key("Chicken thighs (boneless, skinless), cubed") == "chicken thighs"
    assert ingredient_key("  Heavy   cream  ") == "heavy cream"


def test_static_file_stays_inside_root(tmp_path):
    root = tmp_path / "static"
    (root / "assets").mkdir(parents=True)
    (root / "assets" / "app.js").write_text("x")
    (tmp_path / "secret.txt").write_text("no")
    assert static_file(root, "assets/app.js") == (root / "assets" / "app.js").resolve()
    for bad in (
        "../secret.txt",
        "assets/../../secret.txt",
        str(tmp_path / "secret.txt"),
        "",
        "assets",
    ):
        assert static_file(root, bad) is None


def _resolves_to(monkeypatch, *ips):
    def fake(host, port, *a, **kw):
        return [
            (socket.AF_INET6 if ":" in ip else socket.AF_INET, 1, 6, "", (ip, port)) for ip in ips
        ]

    monkeypatch.setattr(web_import.socket, "getaddrinfo", fake)


def test_fetch_connects_to_the_checked_address(monkeypatch):
    _resolves_to(monkeypatch, "93.184.215.14")
    target, headers, ext = web_import._pinned("https://www.example.com/recipe?id=1#top")
    assert target == "https://93.184.215.14:443/recipe?id=1"
    assert headers == {"Host": "www.example.com"} and ext == {"sni_hostname": "www.example.com"}

    _resolves_to(monkeypatch, "2606:2800:21f:cb07:6820:80da:af6b:8b2c")
    target, headers, ext = web_import._pinned("http://example.com:8080/a")
    assert target == "http://[2606:2800:21f:cb07:6820:80da:af6b:8b2c]:8080/a"
    assert headers == {"Host": "example.com:8080"} and ext == {}


@pytest.mark.parametrize(
    "ips",
    [
        ("127.0.0.1",),
        ("10.1.2.3",),
        ("172.18.0.5",),
        ("169.254.169.254",),
        ("::1",),
        ("::ffff:127.0.0.1",),
        ("fd00::1",),
        ("93.184.215.14", "192.168.1.179"),
        ("2002:7f00:1::1",),  # 6to4 carrying 127.0.0.1
        ("2002:c0a8:1b3::",),  # 6to4 carrying 192.168.1.179
        ("64:ff9b::7f00:1",),  # NAT64 carrying 127.0.0.1
        ("2001:0:4136:e378:8000:63bf:3fff:fdd2",),  # Teredo; the client is 192.0.2.45
    ],
)
def test_fetch_refuses_private_addresses(monkeypatch, ips):
    _resolves_to(monkeypatch, *ips)
    with pytest.raises(web_import.ImportError_):
        web_import._pinned("https://sneaky.example.com/")


@pytest.mark.parametrize(
    "url", ["ftp://example.com/x", "file:///etc/passwd", "https:///nohost", "http://x.com:99999/"]
)
def test_fetch_refuses_odd_links(monkeypatch, url):
    _resolves_to(monkeypatch, "93.184.215.14")
    with pytest.raises(web_import.ImportError_):
        web_import._pinned(url)


def test_product_search_term_drops_the_house_brand_boilerplate():
    from app.services.grocery import product_search_term, search_term

    assert (
        product_search_term("365 by Whole Foods Market, Vegetable Oil, 32 Fl Oz")
        == "365 Vegetable Oil 32 Fl Oz"
    )
    assert (
        product_search_term("Calise Bakery Sub Rolls (6 ct), 18 Oz")
        == "Calise Bakery Sub Rolls 18 Oz"
    )
    assert search_term("Chicken thighs (boneless), cubed") == "Chicken thighs"
    _fast(product_search_term, "(" * 50_000)
    _fast(search_term, "(" * 50_000)
