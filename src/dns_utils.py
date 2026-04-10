"""
DNS utilities : résolution MX, détection provider, catch-all pre-check.
"""
import asyncio
import random
import string
from enum import Enum
from typing import Optional

import dns.asyncresolver
import dns.exception
from loguru import logger


class MailProvider(str, Enum):
    GOOGLE = "google"           # Google Workspace → SMTP bloqué (always 250)
    MICROSOFT = "microsoft"     # Microsoft 365 / Exchange → SMTP bloqué
    ZOHO = "zoho"
    PROOFPOINT = "proofpoint"   # Filtre anti-spam corporate → souvent bloqué
    MIMECAST = "mimecast"       # Filtre anti-spam → souvent bloqué
    CUSTOM = "custom"           # Serveur propre → SMTP généralement utilisable


# MX hostname patterns → provider
MX_PROVIDER_MAP = {
    "google.com": MailProvider.GOOGLE,
    "googlemail.com": MailProvider.GOOGLE,
    "aspmx.l.google.com": MailProvider.GOOGLE,
    "outlook.com": MailProvider.MICROSOFT,
    "hotmail.com": MailProvider.MICROSOFT,
    "protection.outlook.com": MailProvider.MICROSOFT,
    "mail.protection.outlook.com": MailProvider.MICROSOFT,
    "zoho.com": MailProvider.ZOHO,
    "zohomail.com": MailProvider.ZOHO,
    "pphosted.com": MailProvider.PROOFPOINT,
    "proofpoint.com": MailProvider.PROOFPOINT,
    "mimecast.com": MailProvider.MIMECAST,
}


async def get_mx_records(domain: str) -> list[tuple[int, str]]:
    """
    Retourne la liste des MX records triés par priorité (priority, hostname).
    Retourne [] si le domaine n'a pas de MX.
    """
    try:
        resolver = dns.asyncresolver.Resolver()
        resolver.timeout = 5
        resolver.lifetime = 8
        answers = await resolver.resolve(domain, "MX")
        records = [(r.preference, str(r.exchange).rstrip(".").lower()) for r in answers]
        records.sort(key=lambda x: x[0])
        return records
    except (dns.exception.DNSException, Exception) as e:
        logger.debug(f"MX lookup failed for {domain}: {e}")
        return []


async def get_primary_mx(domain: str) -> Optional[str]:
    """Retourne le MX de priorité la plus basse (primary)."""
    records = await get_mx_records(domain)
    if not records:
        return None
    return records[0][1]


def detect_provider(mx_host: str) -> MailProvider:
    """Identifie le fournisseur mail depuis le hostname MX."""
    mx_lower = mx_host.lower()
    for pattern, provider in MX_PROVIDER_MAP.items():
        if pattern in mx_lower:
            return provider
    return MailProvider.CUSTOM


def is_smtp_verifiable(provider: MailProvider) -> bool:
    """
    Retourne True si le provider permet la vérification SMTP.
    Google/Microsoft bloquent RCPT TO — ils répondent toujours 250.
    """
    return provider in (MailProvider.CUSTOM, MailProvider.ZOHO)


async def has_valid_mx(domain: str) -> bool:
    """Vérifie qu'un domaine a bien des enregistrements MX valides."""
    records = await get_mx_records(domain)
    return len(records) > 0


def _random_email(domain: str) -> str:
    """Génère une adresse email aléatoire impossible (pour catch-all test)."""
    rand = "".join(random.choices(string.ascii_lowercase + string.digits, k=16))
    return f"catchall_probe_{rand}@{domain}"


async def domain_info(domain: str) -> dict:
    """
    Retourne toutes les infos DNS d'un domaine en un appel.
    {
        "has_mx": bool,
        "primary_mx": str | None,
        "provider": MailProvider,
        "smtp_verifiable": bool,
    }
    """
    mx_records = await get_mx_records(domain)
    if not mx_records:
        return {
            "has_mx": False,
            "primary_mx": None,
            "provider": None,
            "smtp_verifiable": False,
        }

    primary_mx = mx_records[0][1]
    provider = detect_provider(primary_mx)
    verifiable = is_smtp_verifiable(provider)

    return {
        "has_mx": True,
        "primary_mx": primary_mx,
        "provider": provider,
        "smtp_verifiable": verifiable,
    }
