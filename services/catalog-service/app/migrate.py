"""python -m app.migrate: applies the migrations and the reference data (one-shot container)."""
import logging

from app.main import MIGRATIONS
from app.seed import run
from app.settings import Settings
from ticketguard_common.db import upgrade

if __name__ == "__main__":
    url = Settings().database_url
    upgrade(MIGRATIONS, url)
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("catalog.seed").info("venues created: %d", run(url))
