"""
Vérification SMTP directe via RCPT TO.
Technique : connexion raw sur port 25 du serveur MX, sans envoyer d'email.

⚠️  Prérequis VPS :
    - Port 25 OUTBOUND débloqué (contacter l'hébergeur si besoin)
    - PTR record configuré sur l'IP du VPS → HELO_DOMAIN
    - Ne pas abuser : max 1 req/domaine/0.5s sinon ban IP
"""
import asyncio
import random
import string
from dataclasses import dataclass, field
from typing import Optional

from loguru import logger
from tenacity import retry, stop_after_attempt, wait_fixed, retry_if_exception_type

from .config import get_settings
from .models import SMTPStatus

settings = get_settings()

# Semaphore global pour limiter la concurrence
_semaphore: Optional[asyncio.Semaphore] = None

# Rate limiting par domaine MX (évite le ban)
_domain_last_call: dict[str, float] = {}
_domain_lock: asyncio.Lock = asyncio.Lock()


def get_semaphore() -> asyncio.Semaphore:
    global _semaphore
    if _semaphore is None:
        _semaphore = asyncio.Semaphore(settings.smtp_concurrency)
    return _semaphore


@dataclass
class SMTPResponse:
    code: int
    message: str

    @property
    def is_ok(self) -> bool:
        return self.code == 250

    @property
    def is_reject(self) -> bool:
        return self.code in (550, 551, 552, 553, 554, 450, 421)


async def _read_response(reader: asyncio.StreamReader) -> SMTPResponse:
    """Lit une réponse SMTP (potentiellement multi-lignes)."""
    full_message = ""
    code = 0
    while True:
        line = await asyncio.wait_for(reader.readline(), timeout=settings.smtp_timeout)
        decoded = line.decode("utf-8", errors="replace").strip()
        if len(decoded) < 3:
            break
        code = int(decoded[:3])
        full_message += decoded[4:] if len(decoded) > 4 else ""
        # Continuation si le 4ème char est '-'
        if len(decoded) > 3 and decoded[3] == "-":
            continue
        break
    return SMTPResponse(code=code, message=full_message)


async def _smtp_check(email: str, mx_host: str) -> SMTPStatus:
    """
    Teste un email via SMTP RCPT TO sur le MX donné.
    Retourne VALID / INVALID / UNKNOWN.
    """
    reader = writer = None
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(mx_host, 25),
            timeout=settings.smtp_timeout,
        )

        # Banner
        resp = await _read_response(reader)
        if resp.code != 220:
            return SMTPStatus.UNKNOWN

        # EHLO
        writer.write(f"EHLO {settings.helo_domain}\r\n".encode())
        await writer.drain()
        resp = await _read_response(reader)
        if resp.code not in (250, 220):
            return SMTPStatus.UNKNOWN

        # MAIL FROM
        writer.write(f"MAIL FROM:<{settings.smtp_from}>\r\n".encode())
        await writer.drain()
        resp = await _read_response(reader)
        if resp.code != 250:
            return SMTPStatus.UNKNOWN

        # RCPT TO — c'est ici que la magie opère
        writer.write(f"RCPT TO:<{email}>\r\n".encode())
        await writer.drain()
        resp = await _read_response(reader)

        # QUIT propre
        try:
            writer.write(b"QUIT\r\n")
            await writer.drain()
        except Exception:
            pass

        if resp.code == 250:
            return SMTPStatus.VALID
        elif resp.code in (550, 551, 552, 553, 554):
            return SMTPStatus.INVALID
        else:
            # 450, 421, 452 = greylisting/temp errors → on reessaie pas
            return SMTPStatus.UNKNOWN

    except asyncio.TimeoutError:
        logger.debug(f"SMTP timeout on {mx_host} for {email}")
        return SMTPStatus.UNKNOWN
    except ConnectionRefusedError:
        logger.debug(f"SMTP port 25 refused by {mx_host}")
        return SMTPStatus.BLOCKED
    except OSError as e:
        logger.debug(f"SMTP OS error ({mx_host}): {e}")
        return SMTPStatus.UNKNOWN
    finally:
        if writer:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass


async def _rate_limit(mx_host: str):
    """Délai entre deux requêtes vers le même serveur MX."""
    import time
    async with _domain_lock:
        last = _domain_last_call.get(mx_host, 0)
        elapsed = time.monotonic() - last
        if elapsed < settings.smtp_rate_limit_delay:
            await asyncio.sleep(settings.smtp_rate_limit_delay - elapsed)
        _domain_last_call[mx_host] = time.monotonic()


async def verify_email(email: str, mx_host: str) -> SMTPStatus:
    """
    Point d'entrée public. Gère la concurrence + rate limiting.
    """
    async with get_semaphore():
        await _rate_limit(mx_host)
        return await _smtp_check(email, mx_host)


async def detect_catch_all(domain: str, mx_host: str) -> bool:
    """
    Teste un email aléatoire impossible.
    Si le serveur répond 250 → catch-all (accepte tout).
    Dans ce cas, SMTP n'est pas discriminant pour ce domaine.
    """
    rand = "".join(random.choices(string.ascii_lowercase + string.digits, k=20))
    probe = f"zzz_probe_{rand}@{domain}"

    status = await verify_email(probe, mx_host)
    is_catch_all = status == SMTPStatus.VALID

    if is_catch_all:
        logger.info(f"Domain {domain} is catch-all (SMTP not discriminant)")

    return is_catch_all


async def verify_candidates(
    candidates: list[tuple[str, str]],
    mx_host: str,
    domain: str,
    stop_on_first_valid: bool = True,
) -> list[tuple[str, str, SMTPStatus]]:
    """
    Vérifie une liste de (email, pattern) en séquence.
    S'arrête dès le premier VALID si stop_on_first_valid=True.

    Retourne [(email, pattern, smtp_status), ...]
    """
    # D'abord vérifier si le domaine est catch-all
    is_catch_all = await detect_catch_all(domain, mx_host)

    results: list[tuple[str, str, SMTPStatus]] = []

    for email, pattern in candidates:
        status = await verify_email(email, mx_host)

        if is_catch_all and status == SMTPStatus.VALID:
            # On ne peut pas faire confiance à un 250 sur un catch-all
            results.append((email, pattern, SMTPStatus.CATCH_ALL))
        else:
            results.append((email, pattern, status))

        if stop_on_first_valid and status == SMTPStatus.VALID and not is_catch_all:
            break

    return results
