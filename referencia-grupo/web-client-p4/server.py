#!/usr/bin/env python3
"""Minimal local web server + CORS-free reverse proxy for TicketGuard web-client.

Pure Python 3 standard library (no pip install needed).
Mirrors the nginx static-client + gateway layout defined in docs/SAD.md:
  /*                           -> static HTML/CSS/JS files
  /api/auth/*                  -> http://localhost:8001/* (auth-service)
  /api/profile/*               -> http://localhost:8002/* (profile-service)
  /api/demo-checkout*          -> temporary P3 reservation-service facade -> payment-service:8003
                                  (adds X-Service-Token server-side; browser never holds it)
  /api/demo-tickets/cancel     -> temporary P3 cancellation facade -> payment-service refunds
  /operator/*                  -> local Operator console endpoints (SAD §1.2 local access only)

Usage:
  python3 web-client/server.py --port 8080
"""

from __future__ import annotations

import argparse
import base64
import json
import mimetypes
import os
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

WEB_DIR = Path(__file__).resolve().parent
AUTH_BASE = os.environ.get("AUTH_SERVICE_URL", "http://localhost:8001")
PROFILE_BASE = os.environ.get("PROFILE_SERVICE_URL", "http://localhost:8002")
PAYMENT_BASE = os.environ.get("PAYMENT_SERVICE_URL", "http://localhost:8003")
PSP_BASE = os.environ.get("PSP_SIM_URL", "http://localhost:8004")
RABBIT_API = os.environ.get("RABBITMQ_API_URL", "http://localhost:15672")
RABBIT_EXCHANGE = os.environ.get("RABBITMQ_EXCHANGE", "ticketguard.events")
INTERNAL_SERVICE_TOKEN = os.environ.get("PAYMENT_SERVICE_TOKEN", "reservation-p3-service-token")

AUTH_DB_CONTAINER = os.environ.get("AUTH_DB_CONTAINER", "p4-microservices-auth_db-1")
PROFILE_DB_CONTAINER = os.environ.get("PROFILE_DB_CONTAINER", "p4-microservices-profile_db-1")
PAYMENT_DB_CONTAINER = os.environ.get("PAYMENT_DB_CONTAINER", "p4-microservices-payment_db-1")


def http_call(
    method: str,
    url: str,
    body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 5.0,
) -> tuple[int, Any, int]:
    req_headers = {"Accept": "application/json"}
    raw_body = None
    if body is not None:
        raw_body = json.dumps(body).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=raw_body, headers=req_headers, method=method)
    t0 = time.perf_counter()
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            ms = int((time.perf_counter() - t0) * 1000)
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                parsed = json.loads(raw) if raw else None
            except json.JSONDecodeError:
                parsed = raw
            return resp.status, parsed, ms
    except urllib.error.HTTPError as exc:
        ms = int((time.perf_counter() - t0) * 1000)
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else None
        except json.JSONDecodeError:
            parsed = raw
        return exc.code, parsed, ms


def psql_json(container: str, user: str, db: str, sql: str) -> Any:
    proc = subprocess.run(
        ["docker", "exec", "-i", container, "psql", "-v", "ON_ERROR_STOP=1", "-U", user, "-d", db, "-qAt"],
        input=sql,
        text=True,
        capture_output=True,
        check=False,
        timeout=8,
    )
    if proc.returncode != 0:
        raise RuntimeError(proc.stderr.strip())
    raw = proc.stdout.strip()
    return json.loads(raw) if raw else None


def check_service(url: str) -> dict[str, Any]:
    try:
        status, body, ms = http_call("GET", url, timeout=2.5)
        return {"ok": status == 200, "status": status, "ms": ms, "body": body if isinstance(body, dict) else None}
    except Exception as exc:
        return {"ok": False, "status": 0, "ms": 0, "error": str(exc)}


def operator_health() -> dict[str, Any]:
    services = {
        "auth": check_service(f"{AUTH_BASE}/health/ready"),
        "profile": check_service(f"{PROFILE_BASE}/health/ready"),
        "payment": check_service(f"{PAYMENT_BASE}/health/ready"),
        "psp_sim": check_service(f"{PSP_BASE}/docs"),
    }

    counts: dict[str, Any] = {}
    for key, container, user, db, sql in [
        (
            "auth_db", AUTH_DB_CONTAINER, "auth_user", "auth_db",
            "SELECT json_build_object('accounts',(SELECT count(*) FROM accounts),'refresh_tokens',(SELECT count(*) FROM refresh_tokens),'outbox',(SELECT count(*) FROM outbox),'outbox_pending',(SELECT count(*) FROM outbox WHERE published_at IS NULL));",
        ),
        (
            "profile_db", PROFILE_DB_CONTAINER, "profile_user", "profile_db",
            "SELECT json_build_object('profiles',(SELECT count(*) FROM profiles),'friendships',(SELECT count(*) FROM friendships),'pending_requests',(SELECT count(*) FROM friend_requests WHERE status='pending' AND expires_at>now()),'processed_messages',(SELECT count(*) FROM processed_messages));",
        ),
        (
            "payment_db", PAYMENT_DB_CONTAINER, "payment_user", "payment_db",
            "SELECT json_build_object('payments',(SELECT count(*) FROM payments),'succeeded',(SELECT count(*) FROM payments WHERE status='SUCCEEDED'),'failed',(SELECT count(*) FROM payments WHERE status='FAILED'),'refunded',(SELECT count(*) FROM payments WHERE status='REFUNDED'),'refunds',(SELECT count(*) FROM refunds),'outbox',(SELECT count(*) FROM outbox),'outbox_pending',(SELECT count(*) FROM outbox WHERE published_at IS NULL),'processed_messages',(SELECT count(*) FROM processed_messages));",
        ),
    ]:
        try:
            counts[key] = psql_json(container, user, db, sql)
        except Exception as exc:
            counts[key] = {"error": str(exc)}

    queues: list[dict[str, Any]] = []
    try:
        creds = base64.b64encode(b"guest:guest").decode("ascii")
        st, data, _ = http_call("GET", f"{RABBIT_API}/api/queues/%2F", headers={"Authorization": f"Basic {creds}"}, timeout=2.5)
        if st == 200 and isinstance(data, list):
            for q in data:
                queues.append({
                    "name": q.get("name"),
                    "messages": q.get("messages", 0),
                    "consumers": q.get("consumers", 0),
                })
    except Exception:
        pass

    return {
        "checked_at": datetime.now(timezone.utc).isoformat(),
        "services": services,
        "counts": counts,
        "queues": queues,
    }


def operator_recent_payments() -> list[dict[str, Any]]:
    data = psql_json(
        PAYMENT_DB_CONTAINER,
        "payment_user",
        "payment_db",
        """
        SELECT COALESCE(json_agg(row_to_json(t)), '[]'::json) FROM (
            SELECT
                p.payment_id::text,
                p.order_id::text,
                p.idempotency_key,
                p.payer_id::text,
                p.amount_minor,
                p.currency,
                p.status,
                p.failure_code,
                p.created_at,
                COALESCE((
                    SELECT sum(r.amount_minor) FROM refunds r WHERE r.payment_id = p.payment_id
                ), 0) AS refunded_minor,
                COALESCE((
                    SELECT count(*) FROM refunds r WHERE r.payment_id = p.payment_id
                ), 0) AS refund_count
            FROM payments p
            ORDER BY p.created_at DESC
            LIMIT 25
        ) t;
        """,
    )
    return data or []


def publish_ticket_cancelled(order_id: str, ticket_id: str, refund_amount_minor: int, reason: str) -> dict[str, Any]:
    event_id = str(uuid.uuid4())
    payload = {
        "event_id": event_id,
        "type": "ticket.cancelled",
        "schema_version": "1",
        "occurred_at": datetime.now(timezone.utc).isoformat(),
        "producer": "reservation-service",
        "data": {
            "ticket_id": ticket_id,
            "order_id": order_id,
            "refund_amount_minor": refund_amount_minor,
            "reason": reason,
        },
    }
    creds = base64.b64encode(b"guest:guest").decode("ascii")
    st, resp, ms = http_call(
        "POST",
        f"{RABBIT_API}/api/exchanges/%2F/{RABBIT_EXCHANGE}/publish",
        body={
            "properties": {"content_type": "application/json", "delivery_mode": 2},
            "routing_key": "ticket.cancelled",
            "payload": json.dumps(payload),
            "payload_encoding": "string",
        },
        headers={"Authorization": f"Basic {creds}"},
        timeout=4.0,
    )
    return {
        "http_status": st,
        "ms": ms,
        "routed": bool(isinstance(resp, dict) and resp.get("routed")),
        "event": payload,
    }


class WebClientHandler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args: Any) -> None:
        sys.stderr.write(f"[web-client] {self.address_string()} - {fmt % args}\n")

    def _read_json(self) -> dict[str, Any]:
        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0:
            return {}
        return json.loads(self.rfile.read(length).decode("utf-8"))

    def _send_json(self, status: int, data: Any) -> None:
        raw = json.dumps(data).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def _proxy(self, target_base: str, stripped_path: str) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        target_url = f"{target_base}{stripped_path}"
        if parsed.query:
            target_url = f"{target_url}?{parsed.query}"

        content_length = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(content_length) if content_length > 0 else None

        fwd_headers: dict[str, str] = {}
        for h in ("Authorization", "Content-Type", "Accept", "X-Request-Id"):
            val = self.headers.get(h)
            if val:
                fwd_headers[h] = val

        req = urllib.request.Request(target_url, data=body, headers=fwd_headers, method=self.command)
        try:
            with urllib.request.urlopen(req, timeout=15.0) as resp:
                resp_body = resp.read()
                self.send_response(resp.status)
                ctype = resp.headers.get("Content-Type")
                if ctype:
                    self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(resp_body)))
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                if resp_body:
                    self.wfile.write(resp_body)
        except urllib.error.HTTPError as exc:
            err_body = exc.read()
            self.send_response(exc.code)
            self.send_header("Content-Type", exc.headers.get("Content-Type", "application/json"))
            self.send_header("Content-Length", str(len(err_body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            if err_body:
                self.wfile.write(err_body)
        except Exception as exc:
            self._send_json(502, {"code": "service_unavailable", "detail": str(exc)})

    def _serve_static(self, rel_path: str) -> None:
        if rel_path in ("", "/"):
            rel_path = "/index.html"
        safe_path = (WEB_DIR / rel_path.lstrip("/")).resolve()
        if not str(safe_path).startswith(str(WEB_DIR)) or not safe_path.is_file():
            self._send_json(404, {"detail": "Not found"})
            return
        data = safe_path.read_bytes()
        ctype, _ = mimetypes.guess_type(str(safe_path))
        self.send_response(200)
        self.send_header("Content-Type", f"{ctype or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        self.wfile.write(data)

    # ── Temporary P3 reservation-service checkout facade (keeps X-Service-Token server-side)

    def _handle_demo_checkout(self) -> None:
        if not self.headers.get("Authorization"):
            self._send_json(401, {"detail": "Authorization Bearer token required."})
            return
        body = self._read_json()
        order_id = body.get("order_id") or str(uuid.uuid4())
        idem_key = body.get("idempotency_key") or f"checkout-{order_id}"
        payload = {
            "order_id": order_id,
            "idempotency_key": idem_key,
            "payer_id": body["payer_id"],
            "amount_minor": int(body["amount_minor"]),
            "currency": body.get("currency", "MXN"),
            "payment_token": body.get("payment_token", "tok_simulated_card"),
        }
        try:
            st, resp, ms = http_call(
                "POST",
                f"{PAYMENT_BASE}/internal/v1/payments",
                body=payload,
                headers={"X-Service-Token": INTERNAL_SERVICE_TOKEN},
                timeout=2.5,
            )
        except Exception:
            self._send_json(202, {
                "order_id": order_id,
                "idempotency_key": idem_key,
                "status": "PAYMENT_UNCERTAIN",
                "retry_after": 5,
                "detail": "payment-service did not respond in time. Never displaying success before reconciliation (S2).",
            })
            return

        if st == 503:
            self._send_json(202, {
                "order_id": order_id,
                "idempotency_key": idem_key,
                "status": "PAYMENT_UNCERTAIN",
                "retry_after": 5,
                "detail": "Payment gateway timeout. Reconciling payment state every 5 s (S2).",
            })
            return

        if st in (200, 201) and isinstance(resp, dict):
            if resp.get("status") == "SUCCEEDED":
                self._send_json(200, {
                    "order_id": order_id,
                    "idempotency_key": idem_key,
                    "status": "PAID",
                    "idempotent_replayed": st == 200,
                    "latency_ms": ms,
                    "payment": resp,
                })
                return
            self._send_json(402, {
                "code": "payment_declined",
                "status": 402,
                "order_id": order_id,
                "idempotency_key": idem_key,
                "failure_code": resp.get("failure_code", "card_declined"),
                "latency_ms": ms,
                "payment": resp,
            })
            return

        self._send_json(st, resp)

    def _handle_demo_reconcile(self, query: str) -> None:
        if not self.headers.get("Authorization"):
            self._send_json(401, {"detail": "Authorization Bearer token required."})
            return
        params = urllib.parse.parse_qs(query)
        idem = (params.get("idempotency_key") or [""])[0]
        if not idem:
            self._send_json(400, {"detail": "idempotency_key required"})
            return
        try:
            q = urllib.parse.urlencode({"idempotency_key": idem})
            st, resp, ms = http_call(
                "GET",
                f"{PAYMENT_BASE}/internal/v1/payments?{q}",
                headers={"X-Service-Token": INTERNAL_SERVICE_TOKEN},
                timeout=3.0,
            )
            self._send_json(st, {"found": st == 200, "latency_ms": ms, "payment": resp})
        except Exception as exc:
            self._send_json(503, {"found": False, "detail": str(exc)})

    def _handle_demo_ticket_cancel(self) -> None:
        if not self.headers.get("Authorization"):
            self._send_json(401, {"detail": "Authorization Bearer token required."})
            return
        body = self._read_json()
        payment_id = body["payment_id"]
        payload = {
            "ticket_id": body["ticket_id"],
            "amount_minor": int(body["amount_minor"]),
            "reason": body.get("reason", "holder_cancellation_r12"),
        }
        try:
            st, resp, ms = http_call(
                "POST",
                f"{PAYMENT_BASE}/internal/v1/payments/{payment_id}/refunds",
                body=payload,
                headers={"X-Service-Token": INTERNAL_SERVICE_TOKEN},
                timeout=5.0,
            )
            self._send_json(st, {"idempotent_replayed": st == 200, "latency_ms": ms, "refund": resp})
        except Exception as exc:
            self._send_json(503, {"detail": str(exc)})

    # ── Local Operator Console endpoints (SAD §1.2)

    def _handle_operator(self, path: str, query: str) -> None:
        if self.command == "GET" and path == "/operator/health":
            self._send_json(200, operator_health())
            return

        if self.command == "GET" and path == "/operator/payments":
            try:
                self._send_json(200, {"items": operator_recent_payments()})
            except Exception as exc:
                self._send_json(500, {"detail": str(exc)})
            return

        if self.command == "GET" and path == "/operator/lookup":
            params = urllib.parse.parse_qs(query)
            idem = (params.get("idempotency_key") or [""])[0].strip()
            pid = (params.get("payment_id") or [""])[0].strip()
            if pid:
                url = f"{PAYMENT_BASE}/internal/v1/payments/{urllib.parse.quote(pid)}"
            elif idem:
                url = f"{PAYMENT_BASE}/internal/v1/payments?{urllib.parse.urlencode({'idempotency_key': idem})}"
            else:
                self._send_json(400, {"detail": "Provide idempotency_key or payment_id"})
                return
            try:
                st, resp, ms = http_call("GET", url, headers={"X-Service-Token": INTERNAL_SERVICE_TOKEN})
                self._send_json(200, {"http_status": st, "latency_ms": ms, "body": resp})
            except Exception as exc:
                self._send_json(503, {"detail": str(exc)})
            return

        if self.command == "POST" and path == "/operator/charge":
            body = self._read_json()
            token_mode = body.get("token_mode", "valid")  # valid | empty | omit
            headers: dict[str, str] = {}
            if token_mode == "valid":
                headers["X-Service-Token"] = INTERNAL_SERVICE_TOKEN
            elif token_mode == "empty":
                headers["X-Service-Token"] = ""
            # token_mode == "omit" sends no X-Service-Token header at all

            payload = {
                "order_id": body.get("order_id") or str(uuid.uuid4()),
                "idempotency_key": body.get("idempotency_key") or f"op-{uuid.uuid4().hex[:10]}",
                "payer_id": body.get("payer_id") or str(uuid.uuid4()),
                "amount_minor": int(body.get("amount_minor", 120000)),
                "currency": body.get("currency", "MXN"),
                "payment_token": body.get("payment_token", "tok_operator_demo"),
            }
            try:
                st, resp, ms = http_call("POST", f"{PAYMENT_BASE}/internal/v1/payments", body=payload, headers=headers)
                self._send_json(200, {"http_status": st, "latency_ms": ms, "request": payload, "body": resp})
            except Exception as exc:
                self._send_json(503, {"detail": str(exc)})
            return

        if self.command == "POST" and path == "/operator/refund":
            body = self._read_json()
            pid = body["payment_id"]
            payload = {
                "ticket_id": body.get("ticket_id") or str(uuid.uuid4()),
                "amount_minor": int(body["amount_minor"]),
                "reason": body.get("reason", "cancellation"),
            }
            try:
                st, resp, ms = http_call(
                    "POST",
                    f"{PAYMENT_BASE}/internal/v1/payments/{pid}/refunds",
                    body=payload,
                    headers={"X-Service-Token": INTERNAL_SERVICE_TOKEN},
                )
                self._send_json(200, {"http_status": st, "latency_ms": ms, "request": payload, "body": resp})
            except Exception as exc:
                self._send_json(503, {"detail": str(exc)})
            return

        if self.command == "POST" and path == "/operator/publish-ticket-cancelled":
            body = self._read_json()
            try:
                res = publish_ticket_cancelled(
                    order_id=body["order_id"],
                    ticket_id=body.get("ticket_id") or str(uuid.uuid4()),
                    refund_amount_minor=int(body["refund_amount_minor"]),
                    reason=body.get("reason", "event_cancelled_r15"),
                )
                self._send_json(200, res)
            except Exception as exc:
                self._send_json(503, {"detail": str(exc)})
            return

        self._send_json(404, {"detail": "Unknown operator endpoint"})

    def _dispatch(self) -> None:
        parsed = urllib.parse.urlsplit(self.path)
        path = parsed.path

        if path.startswith("/api/auth/"):
            self._proxy(AUTH_BASE, "/" + path[len("/api/auth/"):])
            return
        if path.startswith("/api/profile/"):
            self._proxy(PROFILE_BASE, "/" + path[len("/api/profile/"):])
            return
        if self.command == "POST" and path == "/api/demo-checkout":
            self._handle_demo_checkout()
            return
        if self.command == "GET" and path == "/api/demo-checkout/reconcile":
            self._handle_demo_reconcile(parsed.query)
            return
        if self.command == "POST" and path == "/api/demo-tickets/cancel":
            self._handle_demo_ticket_cancel()
            return
        if path.startswith("/operator/"):
            self._handle_operator(path, parsed.query)
            return
        if self.command == "GET":
            self._serve_static(path)
            return
        self._send_json(405, {"detail": "Method not allowed"})

    def do_GET(self) -> None:
        self._dispatch()

    def do_POST(self) -> None:
        self._dispatch()

    def do_PATCH(self) -> None:
        self._dispatch()

    def do_DELETE(self) -> None:
        self._dispatch()


def main() -> int:
    parser = argparse.ArgumentParser(description="TicketGuard Web Client Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8080)
    args = parser.parse_args()

    server = ThreadingHTTPServer((args.host, args.port), WebClientHandler)
    print(f"TicketGuard Web Client running at http://{args.host}:{args.port}")
    print(f"  User/Manager Portal -> http://{args.host}:{args.port}/")
    print(f"  Operator P4 Console -> http://{args.host}:{args.port}/operator.html")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
