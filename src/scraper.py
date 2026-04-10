"""
Scraping d'emails :
  1. Site de l'entreprise (homepage + pages contact/team/about)
  2. Moteurs de recherche (DuckDuckGo HTML — sans API)
  3. Common patterns dans les résultats

Aucune API payante. 100% HTTP.
"""
import asyncio
import re
import urllib.parse
from typing import Optional

import httpx
from bs4 import BeautifulSoup
from loguru import logger

from .config import get_settings

settings = get_settings()

# Regex email robuste
EMAIL_REGEX = re.compile(
    r"[a-zA-Z0-9._%+\-]{1,64}@[a-zA-Z0-9.\-]{1,255}\.[a-zA-Z]{2,10}",
    re.IGNORECASE,
)

# Pages à crawler en priorité
PRIORITY_PATHS = [
    "/contact",
    "/contact-us",
    "/contactus",
    "/about",
    "/about-us",
    "/team",
    "/equipe",
    "/notre-equipe",
    "/nous-contacter",
    "/mentions-legales",
    "/impressum",
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (compatible; EmailEnricher/1.0; "
        "+https://github.com/yourorg/email-enrichment)"
    ),
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "fr,en;q=0.5",
}


def extract_emails_from_html(html: str, target_domain: Optional[str] = None) -> list[str]:
    """
    Extrait les emails depuis un HTML.
    Si target_domain est fourni, filtre uniquement les emails de ce domaine.
    """
    soup = BeautifulSoup(html, "lxml")

    # Supprimer les balises script/style
    for tag in soup(["script", "style"]):
        tag.decompose()

    text = soup.get_text(separator=" ")
    found = set(EMAIL_REGEX.findall(text))

    # Aussi chercher dans les href="mailto:..."
    for a in soup.find_all("a", href=True):
        href = a["href"]
        if href.startswith("mailto:"):
            email = href[7:].split("?")[0].strip()
            if EMAIL_REGEX.match(email):
                found.add(email)

    # Filtrer les emails non-pertinents
    filtered = [
        e.lower() for e in found
        if not _is_junk_email(e)
        and (not target_domain or e.lower().endswith(f"@{target_domain.lower()}"))
    ]

    return filtered


def _is_junk_email(email: str) -> bool:
    """Filtre les emails génériques / exemples / images."""
    junk_patterns = [
        "example.com", "test.com", "domain.com", "email.com",
        "yourname@", "name@", "contact@example", ".png@", ".jpg@",
        "noreply@", "no-reply@", "donotreply@",
        "privacy@", "legal@", "abuse@", "postmaster@",
    ]
    email_lower = email.lower()
    return any(p in email_lower for p in junk_patterns)


async def scrape_website(domain: str, max_pages: int = None) -> list[str]:
    """
    Crawle le site de l'entreprise et retourne les emails trouvés.
    """
    max_pages = max_pages or settings.scraper_max_pages
    emails_found: set[str] = set()
    pages_crawled = 0

    async with httpx.AsyncClient(
        headers=HEADERS,
        timeout=settings.scraper_timeout,
        follow_redirects=True,
        verify=False,  # Certains sites ont des certs expirés
    ) as client:

        # Page d'accueil en premier
        urls_to_try = [f"https://{domain}"] + [
            f"https://{domain}{path}" for path in PRIORITY_PATHS
        ]

        for url in urls_to_try:
            if pages_crawled >= max_pages:
                break
            try:
                resp = await client.get(url)
                if resp.status_code == 200 and "text/html" in resp.headers.get("content-type", ""):
                    found = extract_emails_from_html(resp.text, target_domain=domain)
                    emails_found.update(found)
                    pages_crawled += 1

                    if found:
                        logger.debug(f"Scraped {url}: found {found}")

            except (httpx.RequestError, httpx.HTTPStatusError) as e:
                logger.debug(f"Scrape failed for {url}: {e}")
                continue

    return list(emails_found)


async def search_email_duckduckgo(
    first_name: str,
    last_name: str,
    domain: str,
) -> list[str]:
    """
    Cherche des emails via DuckDuckGo HTML (sans API).
    Requêtes : '"firstname lastname" "@domain.com"'
    """
    emails_found: set[str] = set()

    queries = [
        f'"{first_name} {last_name}" "@{domain}"',
        f'"{first_name} {last_name}" site:{domain}',
        f'"{first_name}" "{last_name}" "@{domain}"',
    ]

    async with httpx.AsyncClient(
        headers={
            **HEADERS,
            "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:120.0) Gecko/20100101 Firefox/120.0",
        },
        timeout=settings.scraper_timeout,
        follow_redirects=True,
    ) as client:

        for query in queries[:2]:  # Max 2 requêtes search par contact
            try:
                encoded = urllib.parse.quote_plus(query)
                url = f"https://html.duckduckgo.com/html/?q={encoded}"

                resp = await client.get(url)
                if resp.status_code == 200:
                    found = extract_emails_from_html(resp.text, target_domain=domain)
                    emails_found.update(found)

                # Délai poli entre requêtes search
                await asyncio.sleep(settings.search_delay)

            except (httpx.RequestError, httpx.HTTPStatusError) as e:
                logger.debug(f"DDG search failed: {e}")
                continue

    return list(emails_found)


async def find_emails_for_contact(
    first_name: str,
    last_name: str,
    domain: str,
) -> list[str]:
    """
    Combine scraping site + recherche DDG.
    Retourne tous les emails @domain trouvés.
    """
    # On lance les deux en parallèle
    site_task = asyncio.create_task(scrape_website(domain))
    search_task = asyncio.create_task(
        search_email_duckduckgo(first_name, last_name, domain)
    )

    results = await asyncio.gather(site_task, search_task, return_exceptions=True)

    combined: set[str] = set()
    for r in results:
        if isinstance(r, list):
            combined.update(r)

    logger.info(
        f"Scraping [{first_name} {last_name} @{domain}]: "
        f"found {len(combined)} emails: {combined}"
    )
    return list(combined)
