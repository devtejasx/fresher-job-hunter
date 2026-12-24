"""Fetch the logos of the companies on the site.

    python -m pip install -r requirements-dev.txt
    python -m scripts.fetch_logos             hiring companies without a logo
    python -m scripts.fetch_logos Stripe      this one again
    python -m scripts.fetch_logos --world     the best known on the Company list

Opens the company's own front page (config/company_sites.toml), takes the icon it
shows in browser tabs, and saves it as a small square picture in web/static/logos/.
Sites whose robots.txt does not want that, or that turn programs away, are left
alone: the website then shows the first letter of the name, as before. You can also
put a square picture there yourself, named like the company's page: stripe.webp.
"""

from __future__ import annotations

import html
import io
import re
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import urljoin

import requests
from PIL import Image

from config.settings import PROJECT_ROOT
from openings.companies import slug_of
from scraper.robots import RobotsChecker
from world.fields import GROUPS
from world.store import Wish, WorldList, host_of

SITES_FILE = PROJECT_ROOT / "config" / "company_sites.toml"
LOGO_DIR = PROJECT_ROOT / "web" / "static" / "logos"
WORLD_LOGO_DIR = LOGO_DIR / "world"          # these are named like the website: infosys.com.webp
MAIN_GROUPS = ("finance", "it-service", "it-product")
SIZE = 96                       # shown at up to 54 pixels, sharp on good screens
SMALLEST = 32
PAPER, INK = (255, 255, 255, 255), (19, 24, 56, 255)
HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; JobHunterLogos/1.0)", "Accept-Language": "en"}

_LINK = re.compile(r"<link\b[^>]*>", re.IGNORECASE)
_REL_ICON = re.compile(r"""\brel\s*=\s*["']?[^"'>]*icon""", re.IGNORECASE)
_HREF = re.compile(r"""\bhref\s*=\s*["']([^"']+)""", re.IGNORECASE)
_SIZES = re.compile(r"""\bsizes\s*=\s*["']?(\d+)""", re.IGNORECASE)


def icon_addresses(page: str, address: str) -> list[str]:
    """The icons a page names, best first: big ones, made to stand alone."""
    found: list[tuple[int, str]] = []
    for link in _LINK.findall(page):
        href = _HREF.search(link)
        if not _REL_ICON.search(link) or not href or "mask-icon" in link:
            continue
        url = urljoin(address, html.unescape(href.group(1)))
        if ".svg" in url or url.startswith("data:"):       # Pillow cannot read these
            continue
        size = _SIZES.search(link)
        width = int(size.group(1)) if size else 180 if "apple" in link else 32
        found.append((min(width, 256) + (40 if "apple" in link else 0), url))
    found.sort(key=lambda pair: -pair[0])
    guesses = [urljoin(address, path) for path in ("/apple-touch-icon.png", "/favicon.ico")]
    return list(dict.fromkeys([url for _, url in found] + guesses))[:4]


def tidy(data: bytes) -> Image.Image | None:
    """A square picture that looks right on a white page, or None if it is too small."""
    with Image.open(io.BytesIO(data)) as raw:
        if raw.format == "ICO":
            raw.size = max(raw.info.get("sizes", {raw.size}))
        picture = raw.convert("RGBA")
    box = picture.getchannel("A").getbbox()
    if box is None:
        return None
    picture = picture.crop(box)
    width, height = picture.size
    if max(width, height) < SMALLEST:
        return None

    alpha = picture.getchannel("A")
    edge = [alpha.getpixel(point) for point in
            ((width // 2, 0), (width // 2, height - 1), (0, height // 2), (width - 1, height // 2),
             (width // 6, height // 12), (width - 1 - width // 6, height - 1 - height // 12))]
    square = abs(width - height) <= max(width, height) * 0.08
    if square and min(edge) > 200:                          # it brings its own background
        return picture.resize((SIZE, SIZE), Image.Resampling.LANCZOS)

    pixels = [(r, g, b, a) for r, g, b, a in picture.resize((32, 32)).get_flattened_data() if a > 60]
    light = sum(0.299 * r + 0.587 * g + 0.114 * b for r, g, b, _ in pixels) / max(len(pixels), 1)
    tile = Image.new("RGBA", (SIZE, SIZE), INK if light > 215 else PAPER)
    picture.thumbnail((SIZE * 3 // 4, SIZE * 3 // 4), Image.Resampling.LANCZOS)
    if max(picture.size) < SIZE * 3 // 4:                   # small icons grow a little
        scale = min(SIZE * 3 / 4 / max(picture.size), 2)
        picture = picture.resize((round(picture.width * scale), round(picture.height * scale)), Image.Resampling.LANCZOS)
    tile.alpha_composite(picture, ((SIZE - picture.width) // 2, (SIZE - picture.height) // 2))
    return tile


def fetch(site: str, file: Path) -> str:
    """Save one logo. Returns what happened, for the list on the screen."""
    session = requests.Session()
    session.headers.update(HEADERS)
    robots = RobotsChecker(user_agent="JobHunterLogos")
    try:
        if not robots.is_allowed(f"https://{site}/"):
            return "its robots.txt does not allow it"
        page = session.get(f"https://{site}/", timeout=12)
        if page.status_code != 200:
            return f"answered {page.status_code}"
        for address in icon_addresses(page.text, page.url):
            answer = session.get(address, timeout=12)
            if answer.status_code != 200 or len(answer.content) > 2_000_000:
                continue
            try:
                logo = tidy(answer.content)
            except (OSError, ValueError, SyntaxError):      # not a picture after all
                continue
            if logo is not None:
                file.parent.mkdir(parents=True, exist_ok=True)
                logo.save(file, quality=88, method=6)
                return "saved"
    except requests.RequestException as exc:
        return type(exc).__name__
    return "no usable icon"


def world_sites() -> dict[str, tuple[str, Path]]:
    """The companies people see first on the Company list, and where their logo goes."""
    world, sites = WorldList(), {}
    for group in GROUPS[:-1]:
        many = group.key in MAIN_GROUPS
        for field in group.fields:
            for country, size in (("", 48 if many else 14), ("IN", 48 if many else 8)):
                for company in world.look(Wish(fields=(field.key,), country=country), size=size)[0]:
                    host = host_of(company.site)
                    if host and not company.slug:
                        sites[company.name] = (host, WORLD_LOGO_DIR / f"{host}.webp")
    return sites


def main(wanted: list[str]) -> int:
    if wanted == ["--world"]:
        sites = world_sites()
    else:
        ours: dict[str, str] = tomllib.loads(SITES_FILE.read_text(encoding="utf-8"))["sites"]
        sites = {name: (site, LOGO_DIR / f"{slug_of(name)}.webp") for name, site in ours.items() if not wanted or name in wanted}
    todo = {name: place for name, place in sites.items() if name in wanted or not place[1].exists()}
    print(f"{len(todo)} logos to fetch", flush=True)
    with ThreadPoolExecutor(12) as pool:                    # different sites, so one request each at a time
        results = list(pool.map(lambda pair: (pair[0], fetch(*pair[1])), todo.items()))
    for name, result in results:
        if result != "saved":
            print(f"  {name}: {result}")
    print(f"{sum(result == 'saved' for _, result in results)} saved")
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
