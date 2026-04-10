#!/usr/bin/env python3
"""
CLI batch : enrichit un CSV de contacts.

Usage :
    python scripts/enrich_csv.py input.csv output.csv

Format CSV d'entrée (colonnes attendues, insensible à la casse) :
    first_name, last_name, domain  (ou company)

Exemple :
    first_name,last_name,domain
    Jean,Dupont,acme.fr
    Marie,Martin,techcorp.com
"""
import asyncio
import sys
import os
import time
from pathlib import Path

import pandas as pd
from tqdm import tqdm
from loguru import logger

# Ajouter le répertoire parent au path
sys.path.insert(0, str(Path(__file__).parent.parent))

from src.enricher import enrich
from src.models import EnrichRequest


COLUMN_ALIASES = {
    "first_name": ["first_name", "firstname", "prenom", "prénom", "given_name", "fname"],
    "last_name": ["last_name", "lastname", "nom", "family_name", "lname", "surname"],
    "domain": ["domain", "domaine", "email_domain", "website"],
    "company": ["company", "entreprise", "organization", "org", "company_name"],
}


def find_column(df: pd.DataFrame, aliases: list[str]) -> str | None:
    """Trouve la colonne dans le DataFrame parmi les alias possibles."""
    df_cols_lower = {c.lower().strip(): c for c in df.columns}
    for alias in aliases:
        if alias.lower() in df_cols_lower:
            return df_cols_lower[alias.lower()]
    return None


async def process_csv(input_path: str, output_path: str, concurrency: int = 5):
    df = pd.read_csv(input_path)
    logger.info(f"Loaded {len(df)} contacts from {input_path}")

    # Résolution des colonnes
    col_fn = find_column(df, COLUMN_ALIASES["first_name"])
    col_ln = find_column(df, COLUMN_ALIASES["last_name"])
    col_domain = find_column(df, COLUMN_ALIASES["domain"])
    col_company = find_column(df, COLUMN_ALIASES["company"])

    if not col_fn or not col_ln:
        logger.error("CSV must have first_name and last_name columns")
        sys.exit(1)
    if not col_domain and not col_company:
        logger.error("CSV must have domain or company column")
        sys.exit(1)

    # Colonnes de sortie
    df["email_found"] = None
    df["email_confidence"] = None
    df["email_source"] = None
    df["email_smtp_status"] = None
    df["email_pattern"] = None
    df["mail_provider"] = None
    df["error"] = None

    semaphore = asyncio.Semaphore(concurrency)
    start = time.time()
    found_count = 0

    async def process_row(idx: int, row):
        nonlocal found_count
        async with semaphore:
            req = EnrichRequest(
                first_name=str(row[col_fn]),
                last_name=str(row[col_ln]),
                domain=str(row[col_domain]) if col_domain and pd.notna(row.get(col_domain)) else None,
                company=str(row[col_company]) if col_company and pd.notna(row.get(col_company)) else None,
            )
            result = await enrich(req)

            df.at[idx, "email_found"] = result.email
            df.at[idx, "email_confidence"] = result.confidence
            df.at[idx, "email_source"] = result.source.value if result.source else None
            df.at[idx, "email_smtp_status"] = result.smtp_status.value
            df.at[idx, "email_pattern"] = result.pattern
            df.at[idx, "mail_provider"] = result.mail_provider
            df.at[idx, "error"] = result.error

            if result.found:
                found_count += 1

    tasks = [process_row(idx, row) for idx, row in df.iterrows()]

    # tqdm progress bar
    with tqdm(total=len(tasks), desc="Enriching", unit="contact") as pbar:
        async def wrapped(coro):
            res = await coro
            pbar.update(1)
            return res

        await asyncio.gather(*[wrapped(t) for t in tasks])

    elapsed = time.time() - start
    match_rate = found_count / len(df) * 100 if len(df) > 0 else 0

    df.to_csv(output_path, index=False)

    print(f"\n{'='*50}")
    print(f"Results saved to: {output_path}")
    print(f"Total contacts  : {len(df)}")
    print(f"Emails found    : {found_count} ({match_rate:.1f}%)")
    print(f"Time elapsed    : {elapsed:.1f}s")
    print(f"Speed           : {len(df)/elapsed:.1f} contacts/sec")
    print(f"{'='*50}")


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print(__doc__)
        sys.exit(1)

    input_file = sys.argv[1]
    output_file = sys.argv[2]
    concurrency = int(sys.argv[3]) if len(sys.argv) > 3 else 5

    if not os.path.exists(input_file):
        print(f"Error: file not found: {input_file}")
        sys.exit(1)

    asyncio.run(process_csv(input_file, output_file, concurrency))
