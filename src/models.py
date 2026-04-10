from enum import Enum
from pydantic import BaseModel
from typing import Optional


class SMTPStatus(str, Enum):
    VALID = "valid"
    INVALID = "invalid"
    CATCH_ALL = "catch_all"      # Serveur accepte tout → non discriminant
    UNKNOWN = "unknown"          # Timeout / erreur réseau
    BLOCKED = "blocked"          # Google/Microsoft bloquent le VRFY


class EnrichSource(str, Enum):
    PATTERN_SMTP = "pattern_smtp"       # Pattern généré + confirmé SMTP
    SCRAPE_WEBSITE = "scrape_website"   # Email trouvé sur le site
    SCRAPE_SEARCH = "scrape_search"     # Email trouvé via moteur de recherche
    PATTERN_ONLY = "pattern_only"       # Pattern seul, SMTP non concluant


class EnrichRequest(BaseModel):
    first_name: str
    last_name: str
    domain: Optional[str] = None         # ex: "company.com"
    company: Optional[str] = None        # ex: "Acme Corp" (fallback si pas de domain)
    linkedin_url: Optional[str] = None


class EmailCandidate(BaseModel):
    email: str
    pattern: str                         # ex: "firstname.lastname"
    smtp_status: SMTPStatus = SMTPStatus.UNKNOWN
    confidence: float = 0.0              # 0.0 → 1.0


class EnrichResult(BaseModel):
    request: EnrichRequest
    email: Optional[str] = None
    pattern: Optional[str] = None
    source: Optional[EnrichSource] = None
    smtp_status: SMTPStatus = SMTPStatus.UNKNOWN
    confidence: float = 0.0
    all_candidates: list[EmailCandidate] = []
    domain_is_catch_all: bool = False
    mail_provider: Optional[str] = None  # "google", "microsoft", "custom"
    error: Optional[str] = None

    @property
    def found(self) -> bool:
        return self.email is not None and self.confidence > 0.3
