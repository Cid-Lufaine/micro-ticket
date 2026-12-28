import uuid

from ticketguard_common.auth import CurrentUser


async def get_current_user(user: CurrentUser) -> dict:
    """Reads user and role from the token (SAD 4.5: the user signature is not verified in the demo)."""
    return {"user_id": uuid.UUID(user.user_id), "role": user.role}
