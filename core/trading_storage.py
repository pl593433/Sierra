"""Trading artifact paths and migration from the original flat directory."""

from core.local_data import DATA_DIR

TRADING_DIR = DATA_DIR / "Trading"
PRICE_ALERTS_DIR = TRADING_DIR / "Alerts" / "Price"
STRATEGY_ALERTS_DIR = TRADING_DIR / "Alerts" / "Strategy"
PRICES_DIR = TRADING_DIR / "Prices"
NEWS_DIR = TRADING_DIR / "News"
BRIEFINGS_DIR = TRADING_DIR / "Briefings"
OPTIONS_DIR = TRADING_DIR / "Options"
DEPTH_DIR = PRICES_DIR / "Market Depth"

NEWS_SECTION = "Related news · Publication time not verified where absent"


def _move(source, destination):
    if source.is_file() and not source.is_symlink() and not destination.exists():
        source.rename(destination)
        return True
    return False


def _write_section(data, path):
    try:
        with path.open("x", encoding="utf-8") as file:
            file.write(data.rstrip() + "\n")
    except FileExistsError:
        pass


def save_briefing_sections(name, price, news):
    for section, location in ((price, PRICES_DIR), (news, NEWS_DIR)):
        location.mkdir(parents=True, exist_ok=True)
        _write_section(section, location / name)


def prepare_trading_folders():
    """Run before Sierra starts market workers or opens its alert databases."""
    for path in (PRICE_ALERTS_DIR, STRATEGY_ALERTS_DIR, PRICES_DIR, NEWS_DIR,
                 BRIEFINGS_DIR, OPTIONS_DIR, DEPTH_DIR):
        path.mkdir(parents=True, exist_ok=True)

    for filename, folder in (
        ("price-alerts.sqlite3", PRICE_ALERTS_DIR),
        ("alerts.sqlite3", STRATEGY_ALERTS_DIR),
        ("strategy.json", STRATEGY_ALERTS_DIR),
    ):
        source = TRADING_DIR / filename
        destination = folder / filename
        if _move(source, destination):
            for suffix in ("-journal", "-wal", "-shm"):
                _move(source.with_name(filename + suffix), destination.with_name(filename + suffix))

    for pattern, folder in (("briefing-*.md", BRIEFINGS_DIR), ("option_chain-*.md", OPTIONS_DIR),
                            ("depth-*.md", DEPTH_DIR)):
        for source in TRADING_DIR.glob(pattern):
            target = folder / source.name
            if folder != BRIEFINGS_DIR:
                _move(source, target)
                continue
            if source.is_symlink() or not source.is_file():
                continue
            original = source.read_text(encoding="utf-8", errors="replace")
            prices, marker, news = original.partition(f"\n{NEWS_SECTION}\n")
            if marker:
                metadata = "\n".join(prices.splitlines()[:2])
                save_briefing_sections(source.name, prices, f"{metadata}\n\n{NEWS_SECTION}\n{news}")
            _move(source, target)
