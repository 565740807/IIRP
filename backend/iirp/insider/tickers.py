"""Distinguish a quoted issuer token from a usable market symbol."""
import re

PLACEHOLDERS = {"NONE", "N/A", "NA", "NULL", "UNKNOWN", "NOT APPLICABLE", "--", "-"}


def normalized_ticker(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    symbol = value.strip().upper()
    return symbol if symbol and symbol not in PLACEHOLDERS else None


def well_formed(text: str | None) -> bool:
    """The filed ticker text is one usable code, or share classes of one code ("LEN, LEN.B").

    Words beside a code ("NYSE: KRC", "BALCHEM CO"), spaced letters ("N O G"),
    brackets, slashes and empty or placeholder texts are not well formed.
    """
    from iirp.analysis.insider_windows import provider_symbol

    codes = [normalized_ticker(token) and provider_symbol(token)
             for token in re.split(r"[,;\s]+", (text or "").strip()) if token]
    return bool(codes) and all(codes) and all(code.startswith(codes[0][:2]) for code in codes)


def corrected(text: str | None, sec: str | None) -> str | None:
    """The ticker text to show: SEC's codes for the CIK (``Issuer.sec_tickers``) when the
    filed text is not well formed and SEC lists the CIK, otherwise the filed text."""
    return sec if sec and not well_formed(text) else text


# A filed ticker text that is one plain code. Beside any other ("(SIRI)", "NASDAQ:SVC",
# "BFA, BFB"), SEC's codes for the CIK name the company as well.
PLAIN = "^[A-Z]{1,5}([.-][A-Z])?$"


def save_sec_tickers(s, table) -> int:
    """Keep the codes SEC's ticker table lists for each saved issuer, in the table's order.

    ``table`` is the whole table as ``parse_company_tickers`` reads it; nothing is
    done for an empty one. Issuers the table no longer lists lose their codes.
    Returns the number of issuers changed.
    """
    from sqlalchemy import text

    codes = {}
    for row in table:
        listed = codes.setdefault(str(row["cik"]).zfill(10), [])
        if (code := str(row["ticker"]).strip().upper().replace(".", "-")) not in listed:
            listed.append(code)
    if not codes:
        return 0
    ids, texts = list(codes), [", ".join(values) for values in codes.values()]
    changed = s.execute(text("""
        UPDATE issuer SET sec_tickers = listed.codes
        FROM unnest(CAST(:ids AS text[]), CAST(:texts AS text[])) AS listed(id, codes)
        WHERE issuer.id = listed.id AND issuer.sec_tickers IS DISTINCT FROM listed.codes"""),
        {"ids": ids, "texts": texts}).rowcount
    changed += s.execute(text("""
        UPDATE issuer SET sec_tickers = NULL
        WHERE sec_tickers IS NOT NULL AND NOT (id = ANY(CAST(:ids AS text[])))"""),
        {"ids": ids}).rowcount
    return changed
