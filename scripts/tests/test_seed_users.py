import re
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1]))

import seed_users  # noqa: E402
import seeder  # noqa: E402

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _core_people() -> list[dict]:
    return [
        {"name": n, "email": seeder.email(n), "role": "user"}
        for g in seeder.GROUPS for n in g
    ] + [seeder.MANAGER, seeder.UNVERIFIED]


def test_build_users_reaches_500_without_collisions():
    core = _core_people()
    core_emails = {p["email"] for p in core}
    core_names = {p["name"] for p in core}
    needed = 500 - len(core)

    users = seed_users.build_users(needed, core_emails)
    again = seed_users.build_users(needed, core_emails)
    assert users == again  # deterministic
    assert len(users) == needed

    emails = [u["email"] for u in users]
    assert len(set(emails)) == needed
    assert not (set(emails) & core_emails)
    assert not ({u["name"] for u in users} & core_names)
    assert all(EMAIL_RE.match(e) and e.isascii() and e == e.lower() for e in emails)
    assert "alice@ticketguard.test" in emails
    for quick in (
        "checo.perez@ticketguard.test",
        "lionel.messi@ticketguard.test",
        "albert.einstein@ticketguard.test",
        "peter.parker@ticketguard.test",
        "queen@ticketguard.test",
        "daft.punk@ticketguard.test",
    ):
        assert quick in emails
    assert sum(1 for u in users if u["role"] in ("artist", "manager")) >= 12


def test_split_recent_friends_produces_both_eligible_and_recent():
    core_emails = {p["email"] for p in _core_people()}
    users = seed_users.build_users(500 - len(core_emails), core_emails)
    for idx, u in enumerate(users):
        u["user_id"] = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"seed-user-{idx}"))
    adj, _, _ = seed_users.build_social_graph(users)
    eligible, recent = seed_users.split_recent_friends(adj, users)
    checo = next(u for u in users if u["email"] == "checo.perez@ticketguard.test")
    assert len(eligible[checo["user_id"]]) >= 12
    assert len(recent[checo["user_id"]]) >= 6
    assert set(eligible[checo["user_id"]]).isdisjoint(recent[checo["user_id"]])
    assert set(eligible[checo["user_id"]]) | set(recent[checo["user_id"]]) == set(adj[checo["user_id"]])


def test_build_social_graph_respects_r4_limit_and_symmetry():
    core_emails = {p["email"] for p in _core_people()}
    users = seed_users.build_users(500 - len(core_emails), core_emails)
    for idx, u in enumerate(users):
        u["user_id"] = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"seed-user-{idx}"))

    adj, pending, external = seed_users.build_social_graph(users)
    again = seed_users.build_social_graph(users)
    assert (adj, pending, external) == again  # deterministic

    user_by_id = {u["user_id"]: u for u in users}
    for uid, friends in adj.items():
        assert uid not in friends  # no self-loops
        assert len(friends) <= seed_users.MAX_FRIENDS  # R4: <= 50
        if user_by_id[uid]["role"] in ("artist", "manager"):
            assert friends == []
        for other in friends:
            assert uid in adj[other]  # symmetric

    total_edges = sum(len(v) for v in adj.values()) // 2
    assert total_edges >= 1000

    alice = next(u for u in users if u["email"] == "alice@ticketguard.test")
    assert len(adj[alice["user_id"]]) == 49
    alice_pending = [sender for sender, recipient in pending if recipient == alice["email"]]
    assert len(alice_pending) == 5
    assert all(sender not in adj[alice["user_id"]] for sender in alice_pending)

    assert len(external) == 10
    all_emails = {u["email"] for u in users} | core_emails
    assert all(recipient not in all_emails and EMAIL_RE.match(recipient) for _, recipient in external)


def test_seed_extra_users_noop_when_target_reached(monkeypatch):
    core = _core_people()
    monkeypatch.setenv("SEED_USERS", "0")
    assert seed_users.seed_extra_users(
        core, auth_url="http://unused", profile_url="http://unused", service_token_secret="s" * 40
    ) == []
    assert seed_users.seed_extra_users(
        core, auth_url="http://unused", profile_url="http://unused",
        service_token_secret="s" * 40, target_total=len(core)
    ) == []
