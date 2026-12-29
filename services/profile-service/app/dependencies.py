import uuid

from ticketguard_common.auth import CurrentUser


async def get_current_user(user: CurrentUser) -> dict:
    """Reads user and role from the token (ticketguard_common.auth verifies its signature)."""
    return {"user_id": uuid.UUID(user.user_id), "role": user.role}
