from sqlalchemy import MetaData

from ticketguard_common.messaging.sql import outbox_table, processed_messages_table

metadata = MetaData()
outbox = outbox_table(metadata)
processed_messages = processed_messages_table(metadata)
