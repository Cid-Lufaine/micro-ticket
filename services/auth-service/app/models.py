from sqlalchemy import MetaData

from ticketguard_common.messaging.sql import outbox_table

metadata = MetaData()
outbox = outbox_table(metadata)
