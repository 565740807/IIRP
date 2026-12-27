"""Built-in execution lanes and registered work identities."""
CORE_LANES = {
    "sec": (2, {"sec_discover", "sec_document", "sec_identity", "sec_earnings", "sec_earnings_document"}),
    "market": (
        1,
        {"market_identity", "market_history", "market_long_history", "market_quote", "market_stock_quotes", "market_earnings"},
    ),
    "compute": (1, {"research_compute"}),
    # Watched companies' overview reads, one company at a time (iirp.overview_snapshots).
    "overview": (1, {"overview_snapshot", "page_snapshot"}),
    "diagnostic": (1, {"fixture_check", "sec_probe", "market_probe"}),
    "maintenance": (1, {"maintenance_backup", "maintenance_clean", "market_long_manage", "index_constituents",
                         "company_size"}),
}
CORE_BATCHES = {"sec_latest", "sec_history", "sec_entity", "sec_filing", "market_history", "market_quotes", "event_dates", "earnings_dates", "maintenance"}
# Purpose codes a batch title names; a batch that states none is named by its kind.
# Collection requests default to "research"; analyses state their kind.
BATCH_PURPOSES = {"research", "monthly", "interval", "insider_window", "sectors", "sector_groups"}


def registered_kinds():
    from iirp.extensions import jobs

    core = {kind for _limit, kinds in CORE_LANES.values() for kind in kinds}
    return core | jobs(core).keys()
