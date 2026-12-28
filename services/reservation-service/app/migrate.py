"""python -m app.migrate: aplica las migraciones (contenedor de un solo uso)."""
from app.main import MIGRATIONS
from app.settings import Settings
from ticketguard_common.db import upgrade

if __name__ == "__main__":
    upgrade(MIGRATIONS, Settings().database_url)
