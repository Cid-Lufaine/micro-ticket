"""python -m app.migrate: applies the migrations (one-shot container)."""
from app.main import MIGRATIONS
from app.settings import settings
from ticketguard_common.db import upgrade

if __name__ == "__main__":
    upgrade(MIGRATIONS, settings.database_url)
