#!/usr/bin/env python3
"""
Outil de diagnostic d'un domaine.
Affiche : MX, provider, catch-all, test SMTP sur un exemple.

Usage :
    python scripts/test_domain.py acme.fr
    python scripts/test_domain.py acme.fr jean.dupont  (teste l'email en plus)
"""
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))

from src.dns_utils import domain_info, detect_catch_all
from src.smtp_verifier import verify_email


async def main():
    if len(sys.argv) < 2:
        print(__doc__)
        sys.exit(1)

    domain = sys.argv[1]
    test_email = sys.argv[2] if len(sys.argv) > 2 else None

    print(f"\n🔍 Domain analysis: {domain}")
    print("-" * 40)

    info = await domain_info(domain)

    if not info["has_mx"]:
        print("❌ No MX records found — domain cannot receive emails")
        return

    print(f"✓ Primary MX   : {info['primary_mx']}")
    print(f"✓ Mail provider: {info['provider'].value if info['provider'] else 'unknown'}")
    print(f"✓ SMTP testable: {'Yes' if info['smtp_verifiable'] else 'No (Google/Microsoft block RCPT TO)'}")

    if info["smtp_verifiable"]:
        print("\n🔍 Catch-all detection...")
        is_catchall = await detect_catch_all(domain, info["primary_mx"])
        print(f"   Catch-all: {'YES ⚠️  (server accepts everything)' if is_catchall else 'NO ✓'}")

        if test_email:
            print(f"\n🔍 Testing email: {test_email}@{domain}")
            status = await verify_email(f"{test_email}@{domain}", info["primary_mx"])
            print(f"   SMTP status: {status.value}")

    print()


asyncio.run(main())
