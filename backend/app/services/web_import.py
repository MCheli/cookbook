"""Import a recipe from a web page.

Most recipe sites publish schema.org/Recipe JSON-LD; that is converted directly, no AI needed.
Pages without it fall back to Claude (on the user's key) reading the page text.

The server fetches the page, so the fetch is locked down: http(s) only, public addresses only
(checked on every redirect hop), a small size cap and a short timeout.
"""

from __future__ import annotations

import asyncio
import ipaddress
import json
import re
import socket
from html import unescape
from urllib.parse import urljoin, urlparse

import httpx

from app.services.quantities import parse_amount

MAX_BYTES = 3_000_000
USER_AGENT = "Mozilla/5.0 (compatible; MarkCheliCookbook/2.0; +https://cookbook.markcheli.com)"


class ImportError_(Exception):
    pass


_NAT64 = ipaddress.ip_network("64:ff9b::/96")


def _embedded_ipv4(ip: ipaddress.IPv6Address) -> ipaddress.IPv4Address | None:
    """The IPv4 address an IPv6 transition address carries (6to4, Teredo, NAT64), if any. That is
    where the traffic ends up, so it is the address to judge."""
    if ip.sixtofour:
        return ip.sixtofour
    if ip.teredo:
        return ip.teredo[1]  # (server, client): the client is the host behind it
    if ip in _NAT64:
        return ipaddress.IPv4Address(int(ip) & 0xFFFFFFFF)
    return None


def _public_ip(host: str, port: int) -> str:
    """The address to connect to for host, or an error if any of its addresses isn't public."""
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise ImportError_("That site's address couldn't be found.") from exc
    addrs = []
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%", 1)[0])
        if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
            ip = ip.ipv4_mapped  # ::ffff:127.0.0.1 is loopback, whatever is_global says
        inner = _embedded_ipv4(ip) if isinstance(ip, ipaddress.IPv6Address) else None
        for candidate in (ip,) if inner is None else (ip, inner):
            if not candidate.is_global or candidate.is_multicast:
                raise ImportError_("That address isn't on the public internet.")
        addrs.append(ip)
    if not addrs:
        raise ImportError_("That site's address couldn't be found.")
    return str(addrs[0])


def _pinned(url: str) -> tuple[str, dict, dict]:
    """Rewrite url to connect to the address that was checked, so a second DNS answer can't
    point the request somewhere private (DNS rebinding). The Host header and TLS name stay the
    site's, so virtual hosting and certificate checks work as normal."""
    parsed = urlparse(url)
    if parsed.scheme not in ("http", "https") or not parsed.hostname:
        raise ImportError_("Only http(s) links can be imported.")
    host = parsed.hostname
    try:
        port = parsed.port or (443 if parsed.scheme == "https" else 80)
    except ValueError as exc:
        raise ImportError_("That link's port isn't valid.") from exc
    ip = _public_ip(host, port)
    netloc = f"[{ip}]:{port}" if ":" in ip else f"{ip}:{port}"
    target = parsed._replace(netloc=netloc, fragment="").geturl()
    host_header = host if parsed.port is None else f"{host}:{parsed.port}"
    extensions = {"sni_hostname": host} if parsed.scheme == "https" else {}
    return target, {"Host": host_header}, extensions


FETCH_DEADLINE = 30  # seconds for the whole fetch, redirects included


async def fetch_page(url: str) -> str:
    """The page's HTML. httpx's timeout is per read, so a server trickling bytes could hold the
    request open for a long time; the whole fetch gets one overall deadline as well."""
    try:
        async with asyncio.timeout(FETCH_DEADLINE):
            return await _fetch(url)
    except TimeoutError:
        raise ImportError_("That page took too long to load.") from None


async def _fetch(url: str) -> str:
    current = url
    async with httpx.AsyncClient(
        timeout=15, follow_redirects=False, headers={"User-Agent": USER_AGENT}
    ) as client:
        for _ in range(5):
            target, headers, extensions = _pinned(current)
            async with client.stream("GET", target, headers=headers, extensions=extensions) as resp:
                if resp.is_redirect and resp.headers.get("location"):
                    current = urljoin(current, resp.headers["location"])
                    continue
                if resp.status_code >= 400:
                    raise ImportError_(f"The page answered {resp.status_code}.")
                chunks, size = [], 0
                async for chunk in resp.aiter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        raise ImportError_("That page is too large to import.")
                    chunks.append(chunk)
                return b"".join(chunks).decode(resp.encoding or "utf-8", errors="replace")
    raise ImportError_("Too many redirects.")


def _walk(node):
    if isinstance(node, list):
        for n in node:
            yield from _walk(n)
    elif isinstance(node, dict):
        yield node
        for key in ("@graph", "mainEntity", "itemListElement"):
            if key in node:
                yield from _walk(node[key])


def find_jsonld_recipe(html: str) -> dict | None:
    for m in re.finditer(
        r"<script[^>]+application/ld\+json[^>]*>(.*?)</script>", html, re.S | re.I
    ):
        try:
            data = json.loads(m.group(1).strip())
        except json.JSONDecodeError:
            continue
        for node in _walk(data):
            t = node.get("@type")
            if t == "Recipe" or (isinstance(t, list) and "Recipe" in t):
                return node
    return None


def _text(v) -> str:
    if isinstance(v, list):
        v = v[0] if v else ""
    return unescape(re.sub(r"<[^>]+>", " ", str(v or ""))).strip()


def _duration(iso: str | None) -> str | None:
    if not iso:
        return None
    m = re.fullmatch(r"P(?:\d+D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:\d+S)?", str(iso).strip())
    if not m or not (m.group(1) or m.group(2)):
        return None
    h, mins = int(m.group(1) or 0), int(m.group(2) or 0)
    return " ".join(p for p in (f"{h} hr" if h else "", f"{mins} min" if mins else "") if p)


def _steps(instructions) -> list[str]:
    out: list[str] = []
    for node in instructions if isinstance(instructions, list) else [instructions]:
        if isinstance(node, str):
            out += [s.strip() for s in re.split(r"\n+", _text(node)) if s.strip()]
        elif isinstance(node, dict):
            if node.get("@type") == "HowToSection":
                out += _steps(node.get("itemListElement", []))
            else:
                t = _text(node.get("text") or node.get("name"))
                if t:
                    out.append(t)
    return out


def split_ingredient(line: str) -> tuple[str | None, str]:
    """'1 lb penne pasta' -> ('1 lb', 'penne pasta'); keeps lines it can't split whole."""
    line = re.sub(r"\s+", " ", line).strip()
    a = parse_amount(line)
    if a is None:
        return None, line
    number_part = line[: len(line) - len(a.rest)].strip()
    rest = a.rest
    unit_m = re.match(
        r"^((?:\([^)]*\)\s*)?(?:lbs?|pounds?|oz|ounces?|cups?|tbsp|tablespoons?|tsp|teaspoons?|cloves?|cans?|"
        r"jars?|packages?|pkgs?|bunch(?:es)?|heads?|slices?|sticks?|pinch(?:es)?|dash(?:es)?|large|medium|small|g|kg|ml|l)\.?)\s+(.*)$",
        rest,
        re.I,
    )
    if unit_m:
        return f"{number_part} {unit_m.group(1)}".strip(), unit_m.group(2).strip()
    return number_part, rest


def jsonld_to_payload(node: dict, url: str) -> dict:
    ingredients = []
    for line in node.get("recipeIngredient") or node.get("ingredients") or []:
        amount, item = split_ingredient(_text(line))
        if item:
            ingredients.append(
                {"group": "Ingredients", "item": item[:240], "amount": (amount or "")[:80] or None}
            )
    yield_text = _text(node.get("recipeYield"))
    category = (
        " ".join(_text(c) for c in (node.get("recipeCategory") or []) if c)
        if isinstance(node.get("recipeCategory"), list)
        else _text(node.get("recipeCategory"))
    )
    blob = f"{_text(node.get('name'))} {category} {_text(node.get('description'))}".lower()
    method = (
        "instapot"
        if "instant pot" in blob or "pressure cook" in blob
        else "crockpot"
        if "slow cook" in blob or "crock" in blob
        else "stovetop-oven"
    )
    return {
        "title": _text(node.get("name"))[:200] or "Imported recipe",
        "emoji": None,
        "method": method,
        "description": _text(node.get("description"))[:2000] or None,
        "servings_text": re.sub(r"\s*servings?$", "", yield_text, flags=re.I)[:60] or None,
        "prep_text": _duration(node.get("prepTime")),
        "cook_text": _duration(node.get("cookTime")),
        "tags": [],
        "ingredients": ingredients,
        "steps": _steps(node.get("recipeInstructions") or []),
        "grocery": [],
        "source": "import",
        "source_url": url,
        "visibility": "private",
        "status": "draft",
    }


def page_text(html: str, limit: int = 40_000) -> str:
    html = re.sub(r"(?is)<(script|style|noscript|svg|nav|footer|header)[^>]*>.*?</\1>", " ", html)
    text = unescape(re.sub(r"<[^>]+>", " ", html))
    return re.sub(r"\s+", " ", text).strip()[:limit]
