"""
Orchestrateur principal — Waterfall 100% gratuit.

Ordre d'exécution :
  1. DNS check (domaine valide ?)
  2. Scraping site web (email exact trouvé ?)
  3. Déduction du pattern depuis emails trouvés
  4. Génération de tous les patterns candidats
  5. Vérification SMTP (si provider supporte)
  6. Scoring de confiance + sélection du meilleur résultat
  7. Fallback : pattern le plus fréquent sans confirmation SMTP

Coût total : 0€
"""
import asyncio
from loguru import logger

from .config import get_settings
from .dns_utils import domain_info, MailProvider
from .models import (
    EmailCandidate, EnrichRequest, EnrichResult,
    EnrichSource, SMTPStatus,
)
from .patterns import generate_patterns, detect_domain_pattern
from .scraper import find_emails_for_contact
from .smtp_verifier import verify_candidates

settings = get_settings()


# ---------------------------------------------------------------------------
# Scoring de confiance
# ---------------------------------------------------------------------------

def _score(
    source: EnrichSource,
    smtp_status: SMTPStatus,
    pattern_rank: int,
    is_catch_all: bool,
) -> float:
    """
    Score de confiance 0.0–1.0.

    Règles :
    - Email trouvé exact sur le site = 0.98
    - SMTP VALID + top-5 pattern = 0.90–0.95
    - SMTP VALID + pattern rare = 0.80–0.88
    - Catch-all + top pattern = 0.55
    - Pattern seul (Google/MS) + top-3 = 0.50–0.60
    - Pattern seul + rang élevé = 0.30
    """
    if source == EnrichSource.SCRAPE_WEBSITE:
        return 0.98

    if source == EnrichSource.SCRAPE_SEARCH and smtp_status == SMTPStatus.VALID:
        return 0.95

    if smtp_status == SMTPStatus.VALID and not is_catch_all:
        base = 0.95
        penalty = min(pattern_rank * 0.01, 0.15)
        return round(base - penalty, 2)

    if is_catch_all:
        base = 0.60
        penalty = min(pattern_rank * 0.03, 0.25)
        return round(base - penalty, 2)

    # SMTP non dispo (Google/MS) — confiance basée uniquement sur le rang
    if smtp_status == SMTPStatus.BLOCKED or smtp_status == SMTPStatus.UNKNOWN:
        if pattern_rank == 0:
            return 0.58
        elif pattern_rank <= 2:
            return 0.50
        elif pattern_rank <= 5:
            return 0.40
        else:
            return 0.28

    return 0.20


# ---------------------------------------------------------------------------
# Pipeline principal
# ---------------------------------------------------------------------------

async def enrich(request: EnrichRequest) -> EnrichResult:
    result = EnrichResult(request=request)

    # --- Résolution du domaine ---
    domain = request.domain
    if not domain and request.company:
        # TODO: résolution nom entreprise → domaine via scraping (phase 2)
        result.error = "domain required (company-to-domain resolution not yet implemented)"
        return result

    if not domain:
        result.error = "domain or company required"
        return result

    domain = domain.lower().strip().removeprefix("www.")

    # --- Étape 1 : DNS ---
    logger.info(f"[{request.first_name} {request.last_name}] DNS check for {domain}")
    dns = await domain_info(domain)

    if not dns["has_mx"]:
        result.error = f"No MX record for {domain}"
        return result

    result.mail_provider = dns["provider"].value if dns["provider"] else None
    mx_host: str = dns["primary_mx"]
    smtp_ok: bool = dns["smtp_verifiable"]

    # --- Étape 2 : Scraping web ---
    logger.info(f"[{request.first_name} {request.last_name}] Scraping {domain}")
    scraped_emails = await find_emails_for_contact(
        request.first_name, request.last_name, domain
    )

    # Si on a trouvé l'email exact de cette personne dans le scraping
    exact_match = _find_exact_match(
        scraped_emails, request.first_name, request.last_name
    )
    if exact_match:
        logger.success(
            f"[{request.first_name} {request.last_name}] "
            f"Exact email found via scraping: {exact_match}"
        )
        result.email = exact_match
        result.source = EnrichSource.SCRAPE_WEBSITE
        result.smtp_status = SMTPStatus.VALID
        result.confidence = 0.98
        return result

    # Déduire le pattern depuis les emails trouvés sur le site
    domain_pattern = detect_domain_pattern(scraped_emails, domain) if scraped_emails else None
    if domain_pattern:
        logger.info(f"[{domain}] Detected email pattern from scraping: {domain_pattern}")

    # --- Étape 3 : Génération des patterns candidats ---
    candidates = generate_patterns(request.first_name, request.last_name, domain)
    if not candidates:
        result.error = "Could not generate patterns (invalid name)"
        return result

    # Remonter le pattern détecté du site en première position
    if domain_pattern:
        candidates = _prioritize_pattern(candidates, domain_pattern)

    logger.info(
        f"[{request.first_name} {request.last_name}] "
        f"Generated {len(candidates)} candidates, SMTP verifiable: {smtp_ok}"
    )

    # --- Étape 4 : Vérification SMTP ---
    if smtp_ok and mx_host:
        verified = await verify_candidates(
            candidates[:10],  # Max 10 tentatives SMTP par contact
            mx_host=mx_host,
            domain=domain,
            stop_on_first_valid=True,
        )

        is_catch_all = any(s == SMTPStatus.CATCH_ALL for _, _, s in verified)
        result.domain_is_catch_all = is_catch_all

        # Construire les candidats enrichis
        all_candidates = []
        best: tuple | None = None

        for rank, (email, pattern, status) in enumerate(verified):
            score = _score(
                source=EnrichSource.PATTERN_SMTP,
                smtp_status=status,
                pattern_rank=rank,
                is_catch_all=is_catch_all,
            )
            all_candidates.append(EmailCandidate(
                email=email, pattern=pattern,
                smtp_status=status, confidence=score,
            ))
            if best is None and (
                status == SMTPStatus.VALID
                or (is_catch_all and rank == 0)
            ):
                best = (email, pattern, status, score)

        result.all_candidates = all_candidates

        if best:
            result.email = best[0]
            result.pattern = best[1]
            result.smtp_status = best[2]
            result.confidence = best[3]
            result.source = EnrichSource.PATTERN_SMTP
            logger.success(
                f"[{request.first_name} {request.last_name}] "
                f"Found via SMTP: {result.email} (confidence={result.confidence})"
            )
            return result

    # --- Étape 5 : Fallback pattern seul (Google/MS ou SMTP non conclusif) ---
    # On retourne le top pattern avec une confiance modérée
    if candidates:
        top_email, top_pattern = candidates[0]

        # Si on a trouvé des emails sur le site, le pattern détecté a plus de poids
        if domain_pattern and domain_pattern == top_pattern:
            confidence = 0.62
        elif dns["provider"] in (MailProvider.GOOGLE, MailProvider.MICROSOFT):
            confidence = _score(
                EnrichSource.PATTERN_ONLY,
                SMTPStatus.BLOCKED, 0, False
            )
        else:
            confidence = 0.35

        result.email = top_email
        result.pattern = top_pattern
        result.smtp_status = SMTPStatus.BLOCKED if dns["provider"] in (
            MailProvider.GOOGLE, MailProvider.MICROSOFT
        ) else SMTPStatus.UNKNOWN
        result.confidence = confidence
        result.source = EnrichSource.PATTERN_ONLY

        # Ajouter tous les candidats en fallback pour info
        if not result.all_candidates:
            result.all_candidates = [
                EmailCandidate(email=e, pattern=p, confidence=0.0)
                for e, p in candidates[:10]
            ]

        logger.info(
            f"[{request.first_name} {request.last_name}] "
            f"Fallback pattern: {result.email} (confidence={result.confidence})"
        )

    return result


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _find_exact_match(
    emails: list[str], first_name: str, last_name: str
) -> str | None:
    """
    Cherche dans les emails scrapés un email qui correspond
    à la combinaison prénom/nom de la personne.
    """
    from .patterns import normalize
    fn = normalize(first_name)
    ln = normalize(last_name)

    for email in emails:
        local = email.split("@")[0].lower()
        # Vérifie que le local contient les deux parties du nom
        if fn in local and ln in local:
            return email
        if ln in local and len(fn) >= 1 and local.startswith(fn[0]):
            return email

    return None


def _prioritize_pattern(
    candidates: list[tuple[str, str]], target_pattern: str
) -> list[tuple[str, str]]:
    """
    Remonte les candidats qui correspondent au pattern cible en première position.
    """
    priority = [c for c in candidates if c[1] == target_pattern]
    rest = [c for c in candidates if c[1] != target_pattern]
    return priority + rest


# ---------------------------------------------------------------------------
# Batch processing
# ---------------------------------------------------------------------------

async def enrich_batch(
    requests: list[EnrichRequest],
    concurrency: int = 5,
) -> list[EnrichResult]:
    """
    Enrichit une liste de contacts en parallèle (concurrence limitée).
    """
    semaphore = asyncio.Semaphore(concurrency)

    async def _enrich_one(req: EnrichRequest) -> EnrichResult:
        async with semaphore:
            return await enrich(req)

    tasks = [asyncio.create_task(_enrich_one(r)) for r in requests]
    return await asyncio.gather(*tasks)
