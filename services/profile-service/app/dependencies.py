import uuid

from ticketguard_common.auth import CurrentUser, RegularUser


def get_current_user(user: CurrentUser) -> dict:
    """Reads user and role from the token (ticketguard_common.auth verifies its signature)."""
    return {"user_id": uuid.UUID(user.user_id), "role": user.role}


def get_regular_user(user: RegularUser) -> dict:
    """Strict role separation: only regular user accounts can use friends routes."""
    return {"user_id": uuid.UUID(user.user_id), "role": user.role}
