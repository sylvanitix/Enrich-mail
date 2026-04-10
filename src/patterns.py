"""
Génération de patterns email à partir de prénom / nom / domaine.
Ordered by real-world frequency (empirical data from Hunter/Clearbit studies).
"""
import re
from unidecode import unidecode


def normalize(name: str) -> str:
    """Normalise un prénom/nom : accents, tirets, espaces → ASCII lowercase."""
    name = unidecode(name.strip().lower())
    name = re.sub(r"[^a-z0-9]", "", name)
    return name


def normalize_parts(name: str) -> list[str]:
    """Retourne les parties d'un nom composé (Jean-Pierre → ['jean', 'pierre'])."""
    name = unidecode(name.strip().lower())
    parts = re.split(r"[\s\-_\.]+", name)
    return [re.sub(r"[^a-z0-9]", "", p) for p in parts if p]


def generate_patterns(first_name: str, last_name: str, domain: str) -> list[tuple[str, str]]:
    """
    Retourne une liste ordonnée de (email, pattern_name).
    Ordre = probabilité décroissante basée sur les études de fréquence B2B.

    Source fréquence : Clearbit 2023, Hunter domain analysis, Apollo pattern study.
    Top patterns représentent ~85% des emails corporate.
    """
    f_parts = normalize_parts(first_name)
    l_parts = normalize_parts(last_name)

    if not f_parts or not l_parts:
        return []

    # Première partie du prénom / nom (pour composés)
    f = f_parts[0]
    l = l_parts[0]
    # Nom complet sans séparateur
    f_full = "".join(f_parts)
    l_full = "".join(l_parts)

    fi = f[0] if f else ""       # Initiale prénom
    li = l[0] if l else ""       # Initiale nom

    # f2 = deux premières lettres du prénom
    f2 = f[:2] if len(f) >= 2 else f

    candidates: list[tuple[str, str]] = []

    def add(local: str, pattern: str):
        if local and all(c.isalnum() or c in "._-" for c in local):
            candidates.append((f"{local}@{domain}", pattern))

    # --- Top patterns (~85% coverage) ---
    add(f"{f}.{l}",          "firstname.lastname")       # 1er: ~38%
    add(f"{f}{l}",           "firstnamelastname")        # 2e:  ~12%
    add(f"{fi}{l}",          "flastname")                # 3e:  ~10%
    add(f"{f}",              "firstname")                # 4e:  ~9%
    add(f"{fi}.{l}",         "f.lastname")               # 5e:  ~8%
    add(f"{l}.{f}",          "lastname.firstname")       # 6e:  ~5%
    add(f"{f}_{l}",          "firstname_lastname")       # 7e:  ~4%
    add(f"{f}-{l}",          "firstname-lastname")       # 8e:  ~3%
    add(f"{l}{f}",           "lastnamefirstname")        # 9e:  ~2%
    add(f"{l}",              "lastname")                 # 10e: ~2%
    add(f"{f}{li}",          "firstnameli")              # ~1%
    add(f"{f2}{l}",          "f2lastname")               # ~1%
    add(f"{f}.{li}",         "firstname.l")              # ~1%

    # --- Patterns composés (noms/prénoms multi-parties) ---
    if len(f_parts) > 1:
        f_joined = "".join(f_parts)
        add(f"{f_joined}.{l}",    "fullname.lastname")
        add(f"{f_joined}{l}",     "fullnamelastname")

    if len(l_parts) > 1:
        l_joined = "".join(l_parts)
        add(f"{f}.{l_joined}",    "firstname.fulllastname")
        add(f"{f}{l_joined}",     "firstnamefulllastname")

    # Déduplication en préservant l'ordre
    seen = set()
    result = []
    for email, pattern in candidates:
        if email not in seen:
            seen.add(email)
            result.append((email, pattern))

    return result


def detect_domain_pattern(emails_found: list[str], domain: str) -> str | None:
    """
    À partir d'emails trouvés sur le site de l'entreprise,
    déduit le pattern utilisé (ex: 'firstname.lastname').
    Retourne le pattern le plus fréquent.
    """
    from collections import Counter

    pattern_counts: Counter = Counter()

    for email in emails_found:
        if "@" not in email:
            continue
        local, d = email.split("@", 1)
        if d.lower() != domain.lower():
            continue
        local = local.lower()

        # On essaie de matcher avec les patterns connus
        # Pour ça on teste sur l'email lui-même des heuristiques
        if "." in local:
            parts = local.split(".")
            if len(parts) == 2:
                if len(parts[0]) > 1 and len(parts[1]) > 1:
                    pattern_counts["firstname.lastname"] += 1
                elif len(parts[0]) == 1:
                    pattern_counts["f.lastname"] += 1
        elif len(local) > 4:
            pattern_counts["firstnamelastname"] += 1
        else:
            pattern_counts["firstname"] += 1

    if not pattern_counts:
        return None

    return pattern_counts.most_common(1)[0][0]
