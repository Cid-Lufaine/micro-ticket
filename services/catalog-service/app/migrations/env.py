from app.models import Base
from ticketguard_common.db import run_env

run_env(Base.metadata)
