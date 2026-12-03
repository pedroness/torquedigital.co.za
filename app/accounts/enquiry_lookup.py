"""Look up an enquiry's company from its website and Google Maps share link.

Runs after the enquiry is saved (see ``start_lookup``). Never raises to the
caller: every failure is written to ``lookup_note`` and the enquiry stays saved.

Sources, in order:

* The submitted value is either a company website or a Google Maps share link.
* From a website: the logo (header logo, then apple-touch-icon, then favicon,
  then og:image as a last resort), the registration number (footer only), any
  Google Maps share link present on the homepage, footer, contact page or an
  embedded map iframe, and the contact-page address.
* From a Google Maps link (submitted or found on the site): place name,
  coordinates and, when the link or page shows one, the address. A Maps address
  is preferred over the website's contact-page address.

No Google API is called and no key is needed. Maps data comes only from the
link itself, the redirects of a short link, and the public page's meta tags.

Every fetch is SSRF-guarded: http/https only, DNS resolved and checked for
public addresses on every hop (the connection is pinned to the checked IP),
limited redirects, size and time.
"""

import http.client
import ipaddress
import json
import logging
import re
import socket
import ssl
import threading
import time
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from html import unescape
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, unquote_plus, urljoin, urlsplit

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import close_old_connections, connection
from django.utils import timezone
from django.utils.text import slugify

logger = logging.getLogger(__name__)

REQUEST_TIMEOUT = 4  # seconds per request
TOTAL_BUDGET = 20  # seconds for the whole lookup
MAX_REDIRECTS = 5
MAX_HTML_BYTES = 1_500_000
MAX_LOGO_BYTES = 2_000_000
USER_AGENT = "Mozilla/5.0 (compatible; TorqueDigitalEnquiryLookup/1.0; +https://torquedigital.co.za)"


class LookupError_(Exception):
    """A fetch was refused or failed. The message is safe to show to admins."""


class Blocked(LookupError_):
    pass


# ------------------------------------------------------------------ Google hosts

_GOOGLE_HOST = re.compile(r"^(?:www\.|maps\.)?google\.(?:com|co\.[a-z]{2}|com\.[a-z]{2}|[a-z]{2})$")


def _host(url):
    try:
        return (urlsplit(url).hostname or "").lower().rstrip(".")
    except ValueError:
        return ""


def is_google_maps_url(url):
    """True for Google Maps place/share URLs (not any Google URL)."""
    try:
        parts = urlsplit(url)
    except ValueError:
        return False
    if parts.scheme not in ("http", "https"):
        return False
    host = (parts.hostname or "").lower().rstrip(".")
    path = parts.path or "/"
    if host == "maps.app.goo.gl":
        return len(path.strip("/")) > 0
    if host == "goo.gl":
        return path.startswith("/maps")
    if _GOOGLE_HOST.match(host):
        if host.startswith("maps."):
            return True
        return path == "/maps" or path.startswith("/maps/") or path.startswith("/maps?")
    return False


def is_google_host(host):
    host = (host or "").lower().rstrip(".")
    return (
        host in ("goo.gl", "maps.app.goo.gl", "consent.google.com")
        or bool(_GOOGLE_HOST.match(host))
    )


def normalise_url(value):
    """Add https:// to a bare domain. Returns '' for an empty value."""
    value = (value or "").strip()
    if not value:
        return ""
    if not re.match(r"^[a-zA-Z][a-zA-Z0-9+.-]*://", value):
        value = "https://" + value.lstrip("/")
    return value


# ------------------------------------------------------------------- SSRF guard

def _ip_is_public(ip):
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return not (
        ip.is_private
        or ip.is_loopback
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    )


def resolve_public(host, port):
    """Resolve ``host`` and return one public IP, or raise Blocked."""
    if not host:
        raise Blocked("no host")
    try:
        literal = ipaddress.ip_address(host.strip("[]").split("%")[0])
    except ValueError:
        literal = None
    if literal is not None:
        if not _ip_is_public(literal):
            raise Blocked(f"{host} is not a public address")
        return str(literal)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise LookupError_(f"could not resolve {host}") from exc
    addresses = []
    for info in infos:
        try:
            addresses.append(ipaddress.ip_address(info[4][0].split("%")[0]))
        except ValueError:
            continue
    if not addresses:
        raise LookupError_(f"could not resolve {host}")
    # Refuse if ANY address is internal, so a mixed answer cannot be used.
    for ip in addresses:
        if not _ip_is_public(ip):
            raise Blocked(f"{host} resolves to a non-public address")
    return str(addresses[0])


def check_url(url, host_ok=None):
    """Validate scheme, host and resolved IP. Returns (parts, ip)."""
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError as exc:
        raise Blocked("invalid URL") from exc
    if parts.scheme not in ("http", "https"):
        raise Blocked("only http and https URLs are fetched")
    if parts.username or parts.password:
        raise Blocked("URLs with credentials are not fetched")
    host = (parts.hostname or "").lower().rstrip(".")
    if host_ok is not None and not host_ok(host):
        raise Blocked(f"redirect to {host} is not allowed")
    port = port or (443 if parts.scheme == "https" else 80)
    return parts, resolve_public(host, port)


class Budget:
    def __init__(self, seconds=TOTAL_BUDGET):
        self.ends = time.monotonic() + seconds

    def timeout(self):
        remaining = self.ends - time.monotonic()
        if remaining <= 0.2:
            raise LookupError_("time budget used up")
        return min(REQUEST_TIMEOUT, remaining)


class Response:
    def __init__(self, url, status, headers, body, truncated=False):
        self.url = url
        self.status = status
        self.headers = headers
        self.body = body
        self.truncated = truncated

    @property
    def content_type(self):
        return (self.headers.get("content-type") or "").split(";")[0].strip().lower()

    def text(self):
        charset = "utf-8"
        match = re.search(r"charset=([\w-]+)", self.headers.get("content-type") or "", re.I)
        if match:
            charset = match.group(1)
        try:
            return self.body.decode(charset, errors="replace")
        except LookupError:
            return self.body.decode("utf-8", errors="replace")


def _raw_get(url, ip, timeout, max_bytes):
    """One GET to an already-checked IP. Does not follow redirects."""
    parts = urlsplit(url)
    host = parts.hostname
    port = parts.port or (443 if parts.scheme == "https" else 80)
    path = parts.path or "/"
    if parts.query:
        path += "?" + parts.query
    sock = socket.create_connection((ip, port), timeout=timeout)
    try:
        if parts.scheme == "https":
            context = ssl.create_default_context()
            sock = context.wrap_socket(sock, server_hostname=host)
            conn = http.client.HTTPSConnection(host, port, timeout=timeout, context=context)
        else:
            conn = http.client.HTTPConnection(host, port, timeout=timeout)
        conn.sock = sock  # pinned: http.client will not reconnect elsewhere
        conn.request(
            "GET",
            path,
            headers={
                "Host": parts.netloc.split("@")[-1],
                "User-Agent": USER_AGENT,
                "Accept": "text/html,application/xhtml+xml,image/*;q=0.8,*/*;q=0.5",
                "Accept-Encoding": "identity",
                "Accept-Language": "en-ZA,en;q=0.9",
            },
        )
        response = conn.getresponse()
        headers = {k.lower(): v for k, v in response.getheaders()}
        length = headers.get("content-length")
        if length and length.isdigit() and int(length) > max_bytes * 4:
            raise LookupError_("response too large")
        body = response.read(max_bytes + 1)
        truncated = len(body) > max_bytes
        return response.status, headers, body[:max_bytes], truncated
    finally:
        try:
            sock.close()
        except OSError:
            pass


def fetch(url, budget, max_bytes=MAX_HTML_BYTES, host_ok=None):
    """GET ``url`` following up to MAX_REDIRECTS redirects, checking every hop."""
    current = url
    for _ in range(MAX_REDIRECTS + 1):
        _, ip = check_url(current, host_ok)
        try:
            status, headers, body, truncated = _raw_get(current, ip, budget.timeout(), max_bytes)
        except LookupError_:
            raise
        except (OSError, http.client.HTTPException, ssl.SSLError) as exc:
            raise LookupError_(f"could not fetch {_host(current)} ({exc.__class__.__name__})") from exc
        if status in (301, 302, 303, 307, 308) and headers.get("location"):
            current = urljoin(current, headers["location"].strip())
            continue
        return Response(current, status, headers, body, truncated)
    raise LookupError_("too many redirects")


# ----------------------------------------------------------------- HTML parsing

VOID = {"area", "base", "br", "col", "embed", "hr", "img", "input", "link", "meta", "param", "source", "track", "wbr"}
BLOCK = {
    "p", "div", "li", "td", "th", "tr", "address", "section", "article", "footer", "header",
    "h1", "h2", "h3", "h4", "h5", "h6", "br", "ul", "ol", "form", "aside", "nav", "main", "dd", "dt", "table",
}


def _attr_text(attrs):
    return " ".join((attrs.get(k) or "") for k in ("id", "class", "role", "aria-label")).lower()


class PageParser(HTMLParser):
    def __init__(self, base_url):
        super().__init__(convert_charrefs=True)
        self.base_url = base_url
        self.stack = []  # (tag, flags)
        self.images = []  # dicts: src, alt, in_header, logo_hint
        self.icons = []  # (rel, href, sizes)
        self.meta = {}
        self.links = []  # (href, text)
        self.iframes = []
        self.ld_json = []
        self.blocks = []  # (text, in_footer, in_address)
        self._buf = []
        self._link = None
        self._script = None

    # flags helpers
    def _flag(self, name):
        return any(flags.get(name) for _, flags in self.stack)

    def _abs(self, href):
        href = (href or "").strip()
        if not href or href.startswith(("javascript:", "mailto:", "tel:", "data:", "#")):
            return ""
        try:
            return urljoin(self.base_url, href)
        except ValueError:
            return ""

    def _flush(self):
        text = re.sub(r"\s+", " ", " ".join(self._buf)).strip()
        self._buf = []
        if text:
            self.blocks.append((text, self._flag("footer"), self._flag("address")))

    def handle_starttag(self, tag, attrs_list):
        attrs = {k.lower(): (v or "") for k, v in attrs_list}
        hint = _attr_text(attrs)
        if tag in BLOCK:
            self._flush()
        if tag == "script":
            self._script = [] if "ld+json" in (attrs.get("type") or "").lower() else None
        if tag == "meta":
            key = (attrs.get("property") or attrs.get("name") or attrs.get("itemprop") or "").lower()
            if key and attrs.get("content"):
                self.meta.setdefault(key, attrs["content"])
        elif tag == "link":
            rel = (attrs.get("rel") or "").lower()
            if "icon" in rel and attrs.get("href"):
                self.icons.append((rel, self._abs(attrs["href"]), attrs.get("sizes") or ""))
        elif tag == "img":
            src = attrs.get("src") or attrs.get("data-src") or attrs.get("data-lazy-src") or ""
            if (not src or src.startswith("data:")) and attrs.get("srcset"):
                src = attrs["srcset"].split(",")[0].strip().split(" ")[0]
            src = self._abs(src)
            if src:
                own = " ".join([hint, (attrs.get("alt") or "").lower(), src.lower().rsplit("/", 1)[-1]])
                self.images.append(
                    {
                        "src": src,
                        "in_header": self._flag("header"),
                        "logo": "logo" in own or self._flag("logo"),
                    }
                )
        elif tag == "iframe":
            src = self._abs(attrs.get("src") or attrs.get("data-src"))
            if src:
                self.iframes.append(src)
        elif tag == "a":
            self._link = [self._abs(attrs.get("href")), []]
        if tag in VOID:
            return
        flags = {}
        if tag == "footer" or "footer" in hint or attrs.get("role", "").lower() == "contentinfo":
            flags["footer"] = True
        if tag == "header" or attrs.get("role", "").lower() == "banner" or re.search(r"header|navbar|masthead|site-branding", hint):
            flags["header"] = True
        if "logo" in hint or "brand" in hint:
            flags["logo"] = True
        if tag == "address" or "address" in hint:
            flags["address"] = True
        self.stack.append((tag, flags))

    def handle_endtag(self, tag):
        if tag in BLOCK:
            self._flush()
        if tag == "script" and self._script is not None:
            self.ld_json.append("".join(self._script))
            self._script = None
        if tag == "a" and self._link is not None:
            href, text = self._link
            if href:
                self.links.append((href, re.sub(r"\s+", " ", " ".join(text)).strip()))
            self._link = None
        for index in range(len(self.stack) - 1, -1, -1):
            if self.stack[index][0] == tag:
                del self.stack[index:]
                break

    def handle_data(self, data):
        if self.stack and self.stack[-1][0] in ("script", "style", "noscript", "template"):
            if self._script is not None and self.stack[-1][0] == "script":
                self._script.append(data)
            return
        self._buf.append(data)
        if self._link is not None:
            self._link[1].append(data)

    def close(self):
        super().close()
        self._flush()


def parse_page(html, base_url):
    parser = PageParser(base_url)
    try:
        parser.feed(html)
        parser.close()
    except Exception:  # html.parser is lenient; keep whatever was parsed
        logger.debug("HTML parse stopped early for %s", base_url, exc_info=True)
    return parser


# ------------------------------------------------------------------ extraction

SA_REG = re.compile(r"\b(\d{4}\s?/\s?\d{6}\s?/\s?\d{2})\b")
REG_LABEL = re.compile(
    r"\b(?:company\s+)?(?:registration|reg\.|reg\b)\s*(?:no\.?|number|nr\.?|#)?\s*[:.\-]?\s*"
    r"([A-Z0-9][A-Z0-9/\-]{3,24}(?:\s?/\s?[A-Z0-9]{2,10})*)",
    re.I,
)


def find_registration_number(page):
    """Registration number from footer text only."""
    footer = [text for text, in_footer, _ in page.blocks if in_footer]
    for text in footer:
        match = SA_REG.search(text)
        if match:
            return re.sub(r"\s+", "", match.group(1))
    for text in footer:
        for match in REG_LABEL.finditer(text):
            value = match.group(1).strip(" .,;-")
            if re.search(r"\d", value) and not re.fullmatch(r"\d{4}", value):
                return value
    return ""


def find_logo_candidates(page):
    seen, out = set(), []

    def add(url, source):
        if url and url not in seen and not urlsplit(url).path.lower().endswith(".svg"):
            seen.add(url)
            out.append((url, source))

    for image in page.images:
        if image["in_header"] and image["logo"]:
            add(image["src"], "header logo")
    for image in page.images:
        if image["logo"]:
            add(image["src"], "logo image")
    for rel, href, _ in page.icons:
        if "apple-touch-icon" in rel:
            add(href, "apple-touch-icon")

    def size_key(icon):
        match = re.match(r"(\d+)", icon[2] or "")
        return -int(match.group(1)) if match else 0

    for rel, href, sizes in sorted(page.icons, key=size_key):
        if "apple-touch-icon" not in rel:
            add(href, "favicon")
    for key in ("og:image", "og:image:url", "twitter:image"):
        if page.meta.get(key):
            add(urljoin(page.base_url, page.meta[key]), "og:image")
    return out


def find_maps_links(page):
    """Google Maps share links actually present on the page (links and iframes)."""
    found = []
    for href, _ in page.links:
        if is_google_maps_url(href):
            found.append(href)
    for src in page.iframes:
        if is_google_maps_url(src):
            found.append(src)
    # Share links are better than embed URLs; keep page order otherwise.
    found.sort(key=lambda u: (0 if _host(u) in ("maps.app.goo.gl", "goo.gl") else 1 if "/embed" not in u else 2))
    unique = []
    for url in found:
        if url not in unique:
            unique.append(url)
    return unique


CONTACT_WORDS = re.compile(r"contact|get in touch|find us|reach us|kontak", re.I)


def find_contact_url(page, site_url):
    site = _host(site_url).removeprefix("www.")
    for href, text in page.links:
        host = _host(href).removeprefix("www.")
        if host != site:
            continue
        if CONTACT_WORDS.search(urlsplit(href).path) or CONTACT_WORDS.search(text or ""):
            return href.split("#")[0]
    return ""


STREET = re.compile(
    r"\b\d+[A-Za-z]?\s+(?:[A-Z][\w'\-]*\s+){1,4}"
    r"(?:Street|St|Road|Rd|Avenue|Ave|Drive|Dr|Lane|Ln|Boulevard|Blvd|Crescent|Cres|Way|Close|Place|Pl|Square|Park|Highway|Hwy)\b\.?",
)
ADDRESS_LABEL = re.compile(r"^\s*(?:physical|postal|street|office|our|business)?\s*address\s*[:\-]?\s*(.*)$", re.I)


def _clean_address(text):
    text = re.sub(r"\s+", " ", unescape(text or "")).strip(" ,;:-")
    return text[:300]


def _ld_addresses(page):
    out = []

    def walk(node):
        if isinstance(node, dict):
            kind = node.get("@type")
            kinds = kind if isinstance(kind, list) else [kind]
            if "PostalAddress" in kinds:
                parts = [node.get(k) for k in ("streetAddress", "addressLocality", "addressRegion", "postalCode", "addressCountry")]
                parts = [p.get("name") if isinstance(p, dict) else p for p in parts]
                text = ", ".join(str(p).strip() for p in parts if p and str(p).strip())
                if text:
                    out.append(text)
            for value in node.values():
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    for raw in page.ld_json:
        try:
            walk(json.loads(raw))
        except (ValueError, TypeError):
            continue
    return out


def find_address(page):
    """Address on a page: JSON-LD PostalAddress, <address>, labelled or street-like text."""
    for text in _ld_addresses(page):
        return _clean_address(text)
    address_blocks = [text for text, _, in_address in page.blocks if in_address]
    if address_blocks:
        joined = ", ".join(address_blocks)
        if re.search(r"\d", joined) and len(joined) <= 300:
            return _clean_address(joined)
    blocks = [text for text, _, _ in page.blocks]
    for index, text in enumerate(blocks):
        match = ADDRESS_LABEL.match(text)
        if match and len(text) < 300:
            rest = match.group(1).strip()
            if not rest and index + 1 < len(blocks):
                rest = blocks[index + 1]
            if rest and re.search(r"\d", rest) and len(rest) <= 300:
                return _clean_address(rest)
    for text in blocks:
        if len(text) <= 250 and STREET.search(text):
            return _clean_address(text)
    return ""


# ------------------------------------------------------------------ Google Maps

_AT = re.compile(r"/@(-?\d{1,3}\.\d+),(-?\d{1,3}\.\d+)")
_DATA = re.compile(r"!3d(-?\d{1,3}\.\d+)!4d(-?\d{1,3}\.\d+)")
_PAIR = re.compile(r"^\s*(-?\d{1,3}\.\d+)\s*,\s*(-?\d{1,3}\.\d+)\s*$")


def _valid_coords(lat, lng):
    try:
        lat, lng = Decimal(lat), Decimal(lng)
    except (InvalidOperation, TypeError):
        return None
    if -90 <= lat <= 90 and -180 <= lng <= 180:
        step = Decimal("0.000001")
        return lat.quantize(step, ROUND_HALF_UP), lng.quantize(step, ROUND_HALF_UP)
    return None


def _split_place(text):
    """'Acme, 12 Main Rd, Cape Town' -> ('Acme', '12 Main Rd, Cape Town')."""
    text = re.sub(r"\s+", " ", text or "").strip()
    if not text:
        return "", ""
    if "," not in text:
        return text, ""
    head, rest = text.split(",", 1)
    if re.match(r"^\d", head.strip()):
        return "", text  # the whole thing is an address
    rest = rest.strip()
    return head.strip(), rest if re.search(r"\d", rest) else ""


def parse_maps_url(url):
    """Place name, address and coordinates from a Google Maps URL. No network."""
    result = {"name": "", "address": "", "lat": None, "lng": None}
    try:
        parts = urlsplit(url)
    except ValueError:
        return result
    path = unquote(parts.path or "")
    query = parse_qs(parts.query)
    coords = None
    match = _DATA.search(path) or _DATA.search(unquote(parts.query))
    if match:
        coords = _valid_coords(*match.groups())
    if coords is None:
        match = _AT.search(path)
        if match:
            coords = _valid_coords(*match.groups())
    place = ""
    segment = re.search(r"/maps/(?:place|search)/([^/@]+)", parts.path or "")
    if segment:
        place = unquote_plus(segment.group(1))
    for key in ("q", "query", "destination", "daddr"):
        if key in query and query[key][0].strip():
            value = query[key][0].strip()
            pair = _PAIR.match(value)
            if pair:
                coords = coords or _valid_coords(*pair.groups())
            elif not place:
                place = value
            break
    if coords is None:
        for key in ("ll", "center", "sll"):
            if key in query:
                pair = _PAIR.match(query[key][0])
                if pair:
                    coords = _valid_coords(*pair.groups())
                    break
    if coords is None and place:
        pair = _PAIR.match(place)
        if pair:
            coords, place = _valid_coords(*pair.groups()), ""
    if place:
        result["name"], result["address"] = _split_place(place)
    if coords:
        result["lat"], result["lng"] = coords
    return result


def parse_maps_page(page):
    """Name/address/coords from a fetched Maps page's meta tags, if present."""
    result = {"name": "", "address": "", "lat": None, "lng": None}
    title = page.meta.get("og:title") or page.meta.get("name") or ""
    if " · " in title:
        name, address = title.split(" · ", 1)
        result["name"], result["address"] = name.strip(), address.strip()
    elif title and title.lower() not in ("google maps",):
        result["name"] = title.strip()
    image = unquote(page.meta.get("og:image") or "")
    match = re.search(r"(?:center|markers)=(-?\d{1,3}\.\d+)[,%2C]+(-?\d{1,3}\.\d+)", image)
    if match:
        coords = _valid_coords(*match.groups())
        if coords:
            result["lat"], result["lng"] = coords
    return result


def lookup_maps(url, budget, notes):
    """Resolve a Maps link (following short-link redirects to Google only)."""
    data = parse_maps_url(url)
    final = url
    try:
        response = fetch(url, budget, host_ok=is_google_host)
        final = response.url
        from_final = parse_maps_url(final)
        for key in ("name", "address", "lat", "lng"):
            if not data[key] and from_final[key]:
                data[key] = from_final[key]
        if response.status == 200 and "html" in response.content_type:
            from_page = parse_maps_page(parse_page(response.text(), final))
            for key in ("name", "address", "lat", "lng"):
                if not data[key] and from_page[key]:
                    data[key] = from_page[key]
    except LookupError_ as exc:
        notes.append(f"Maps: {exc}")
    data["final_url"] = final
    if not (data["name"] or data["address"] or data["lat"] is not None):
        notes.append("Maps: no place or coordinates in the link")
    return data


# ------------------------------------------------------------------------ logo

def _image_ext(data):
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    return ""


image_extension = _image_ext


def download_logo(candidates, budget, notes, attempts=4):
    for url, source in candidates[:attempts]:
        try:
            response = fetch(url, budget, max_bytes=MAX_LOGO_BYTES)
        except LookupError_ as exc:
            notes.append(f"Logo {source}: {exc}")
            continue
        if response.status != 200:
            continue
        if response.truncated:
            notes.append(f"Logo {source}: larger than 2 MB, skipped")
            continue
        ext = _image_ext(response.body)
        if not ext:
            continue  # SVG, ICO or not an image
        return response.body, ext, url, source
    return None


# ---------------------------------------------------------------------- runner

def _page(url, budget):
    response = fetch(url, budget)
    if response.status != 200:
        raise LookupError_(f"{_host(url)} returned HTTP {response.status}")
    if "html" not in response.content_type and response.content_type:
        raise LookupError_(f"{_host(url)} is not an HTML page")
    return parse_page(response.text(), response.url), response.url


def lookup_enquiry(enquiry, budget=None):
    """Fill the enquiry's lookup fields. Saves the enquiry. Never raises."""
    budget = budget or Budget()
    notes = []
    found = {}
    website_address = ""
    maps_url = enquiry.google_maps_url or ""
    maps_source = "submitted" if maps_url else ""
    try:
        if enquiry.website:
            try:
                home, home_url = _page(enquiry.website, budget)
            except LookupError_ as exc:
                notes.append(f"Website: {exc}")
                home = None
            if home is not None:
                if not home.blocks and not home.images:
                    notes.append("Website: page has no readable content (it may need JavaScript)")
                registration = find_registration_number(home)
                if registration:
                    found["registration_number"] = registration
                else:
                    notes.append("No registration number in the footer")
                maps_links = find_maps_links(home)
                contact_url = find_contact_url(home, home_url)
                contact = None
                if contact_url and contact_url.rstrip("/") != home_url.rstrip("/"):
                    try:
                        contact, _ = _page(contact_url, budget)
                    except LookupError_ as exc:
                        notes.append(f"Contact page: {exc}")
                elif not contact_url:
                    notes.append("No contact page link found")
                if contact is not None:
                    website_address = find_address(contact)
                    maps_links += [u for u in find_maps_links(contact) if u not in maps_links]
                if not website_address:
                    website_address = find_address(home)
                if not maps_url and maps_links:
                    maps_url, maps_source = maps_links[0], "website"
                logo = download_logo(find_logo_candidates(home), budget, notes)
                if logo:
                    body, ext, url, source = logo
                    name = f"{slugify(enquiry.company)[:40] or 'company'}-{enquiry.pk}.{ext}"
                    if enquiry.logo:
                        enquiry.logo.delete(save=False)
                    enquiry.logo.save(name, ContentFile(body), save=False)
                    found["logo_source_url"] = url
                else:
                    notes.append("No usable logo (PNG, JPEG, GIF or WebP up to 2 MB)")
        maps = None
        if maps_url:
            maps = lookup_maps(maps_url, budget, notes)
            found["google_maps_url"] = maps_url
            if maps["lat"] is not None:
                found["latitude"], found["longitude"] = maps["lat"], maps["lng"]
            label = maps["name"]
            if maps["lat"] is not None:
                coords = f"{maps['lat']}, {maps['lng']}"
                label = f"{label} ({coords})" if label else coords
            if label:
                found["location"] = label[:255]
        # A Google Maps address is preferred; the website contact page is the fallback.
        if maps and maps["address"]:
            found["address"] = _clean_address(maps["address"])
        elif website_address:
            found["address"] = website_address
        elif enquiry.website or maps_url:
            notes.append("No address found")
        status = "done" if found.get("address") or found.get("location") or found.get("logo_source_url") else "partial"
        if not found and not enquiry.logo:
            status = "failed"
    except Exception as exc:  # never break the enquiry
        logger.exception("Enquiry lookup failed for %s", enquiry.pk)
        notes.append(f"Lookup error: {exc.__class__.__name__}")
        status = "failed"
    for key, value in found.items():
        setattr(enquiry, key, value)
    enquiry.google_maps_source = maps_source if maps_url else ""
    enquiry.lookup_status = status
    enquiry.lookup_note = "; ".join(notes)[:1000]
    enquiry.looked_up_at = timezone.now()
    enquiry.save()
    return enquiry


def run_lookup(enquiry_pk):
    from .models import ProjectApplication

    try:
        enquiry = ProjectApplication.objects.get(pk=enquiry_pk)
    except ProjectApplication.DoesNotExist:
        return None
    try:
        return lookup_enquiry(enquiry)
    except Exception:
        logger.exception("Enquiry lookup crashed for %s", enquiry_pk)
        return None


def _thread_main(enquiry_pk):
    close_old_connections()
    try:
        run_lookup(enquiry_pk)
    finally:
        connection.close()


def start_lookup(enquiry):
    """Start the lookup after the enquiry is saved. Never raises."""
    try:
        if not getattr(settings, "ENQUIRY_LOOKUP_ENABLED", True):
            return None
        if not (enquiry.website or enquiry.google_maps_url):
            return None
        if getattr(settings, "ENQUIRY_LOOKUP_ASYNC", True):
            thread = threading.Thread(target=_thread_main, args=(enquiry.pk,), daemon=True)
            thread.start()
            return thread
        return run_lookup(enquiry.pk)
    except Exception:
        logger.exception("Could not start enquiry lookup for %s", getattr(enquiry, "pk", None))
        return None
