"""python -m app.migrate: applies the migrations (one-shot container)."""
from app.main import MIGRATIONS
from app.settings import Settings
from ticketguard_common.db import upgrade

if __name__ == "__main__":
    upgrade(MIGRATIONS, Settings().database_url)
