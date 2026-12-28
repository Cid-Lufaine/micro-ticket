"""How the service runs: its two roles, and the database connections without a previous ping."""
import os
import subprocess
import sys
from itertools import cycle

import pytest

from conftest import SECRET, URL

S = [f"Z1-R1-S{n:02}" for n in range(1, 26)]


@pytest.mark.parametrize("role,api,loops", [("api", True, False), ("worker", False, True), ("all", True, True)])
def test_each_role_runs_only_its_part(role, api, loops):
    code = ("import ticketguard_common.app as a; seen = []; real = a.create_app\n"
            "def spy(*args, **kw): seen.append(len(kw['tasks'])); return real(*args, **kw)\n"
            "a.create_app = spy\n"
            "import app.main as m; paths = {getattr(r, 'path', '') for r in m.app.routes}\n"
            "print(any(p.startswith('/v1/') for p in m.app.openapi()['paths']), seen[0] > 0, '/health/ready' in paths)")
    env = os.environ | {"ROLE": role, "DATABASE_URL": URL, "RABBITMQ_URL": "amqp://x", "SERVICE_TOKEN_SECRET": SECRET}
    done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True, timeout=60)
    assert done.stdout.split() == [str(api), str(loops), "True"], done.stderr


async def test_after_losing_the_database_connections_only_one_request_fails(make):
    e = await make()
    e._next = cycle(e.clients[:1])  # a single instance: one pool
    buyers = await e.buyers(4)
    user, pass_id, _ = buyers[0]
    assert (await e.hold(user, pass_id, [S[0]])).status_code == 201
    await e.rows("SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                 "WHERE datname = current_database() AND pid <> pg_backend_pid() AND CAST(:e AS uuid) IS NOT NULL")
    codes = []
    for (user, pass_id, _), seat in zip(buyers[1:], S[2:5], strict=True):
        codes.append((await e.hold(user, pass_id, [seat])).status_code)
    assert codes[0] in (201, 503) and codes[1:] == [201, 201]
