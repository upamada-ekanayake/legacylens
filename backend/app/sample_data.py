"""Bundled Python + TypeScript sample project ("shopcore").

The graph is produced by running the real parser over the source below, once per process,
so every symbol, line number, import and HTTP route link shown for the sample is parsed,
not hand-written. No network access is involved.
"""

from functools import lru_cache

from .models import GraphPayload
from .parser import build_graph

SAMPLE_REPO_NAME = "sample/shopcore-py-ts"

SAMPLE_FILES: dict[str, str] = {
    "backend/auth.py": '''"""Handles JWT token validation and session guards."""

import hashlib
import hmac
import time

SESSION_TTL_SECONDS = 3600


class AuthError(Exception):
    """Raised when a token is missing, malformed or expired."""


def sign_token(user_id: str, secret: str, issued_at: int | None = None) -> str:
    issued = int(time.time()) if issued_at is None else issued_at
    payload = f"{user_id}.{issued}"
    signature = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return f"{payload}.{signature}"


def verify_jwt(token: str, secret: str) -> str:
    try:
        user_id, issued, signature = token.rsplit(".", 2)
    except ValueError as exc:
        raise AuthError("malformed token") from exc
    expected = sign_token(user_id, secret, int(issued)).rsplit(".", 1)[1]
    if not hmac.compare_digest(signature, expected):
        raise AuthError("bad signature")
    if time.time() - int(issued) > SESSION_TTL_SECONDS:
        raise AuthError("session expired")
    return user_id


def require_session(authorization: str | None, secret: str) -> str:
    if not authorization or not authorization.startswith("Bearer "):
        raise AuthError("missing bearer token")
    return verify_jwt(authorization.removeprefix("Bearer "), secret)
''',
    "backend/billing.py": '''"""Processes subscription charges and invoice records."""

from dataclasses import dataclass, field
from datetime import datetime, timezone
from uuid import uuid4

PLAN_PRICES_CENTS = {"starter": 900, "team": 4900}

_INVOICES: dict[str, "Invoice"] = {}


@dataclass
class Invoice:
    user_id: str
    plan_id: str
    amount_cents: int
    invoice_id: str = field(default_factory=lambda: uuid4().hex)
    created_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))


class ChargeProcessor:
    def charge(self, user_id: str, plan_id: str) -> Invoice:
        if plan_id not in PLAN_PRICES_CENTS:
            raise ValueError(f"unknown plan {plan_id}")
        return create_invoice(user_id, plan_id)

    def find(self, invoice_id: str) -> Invoice | None:
        return _INVOICES.get(invoice_id)


def create_invoice(user_id: str, plan_id: str) -> Invoice:
    invoice = Invoice(user_id=user_id, plan_id=plan_id, amount_cents=PLAN_PRICES_CENTS[plan_id])
    _INVOICES[invoice.invoice_id] = invoice
    return invoice
''',
    "backend/routes.py": '''"""FastAPI route handlers wired to auth and billing."""

import os

from fastapi import APIRouter, Header, HTTPException

from .auth import AuthError, require_session
from .billing import ChargeProcessor

router = APIRouter(prefix="/api")
processor = ChargeProcessor()
SECRET = os.environ.get("SESSION_SECRET", "")


@router.post("/checkout")
def checkout(plan_id: str, authorization: str | None = Header(default=None)) -> dict[str, object]:
    try:
        user_id = require_session(authorization, SECRET)
    except AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    invoice = processor.charge(user_id, plan_id)
    return {"invoiceId": invoice.invoice_id, "amountCents": invoice.amount_cents}


@router.get("/invoices/{invoice_id}")
def get_invoice(invoice_id: str, authorization: str | None = Header(default=None)) -> dict[str, object]:
    try:
        require_session(authorization, SECRET)
    except AuthError as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    invoice = processor.find(invoice_id)
    if invoice is None:
        raise HTTPException(status_code=404, detail="invoice not found")
    return {"invoiceId": invoice.invoice_id, "amountCents": invoice.amount_cents}
''',
    "frontend/apiClient.ts": '''/** Typed HTTP client calling backend endpoints. */

const API_BASE = process.env.NEXT_PUBLIC_API_URL ?? "";

export interface CheckoutResponse {
  invoiceId: string;
  amountCents: number;
}

export class ApiError extends Error {
  constructor(readonly status: number, message: string) {
    super(message);
  }
}

export async function postCheckout(planId: string, token: string): Promise<CheckoutResponse> {
  const res = await fetch(`${API_BASE}/api/checkout?plan_id=${encodeURIComponent(planId)}`, {
    method: "POST",
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) throw new ApiError(res.status, await res.text());
  return res.json();
}

export async function getInvoice(invoiceId: string, token: string): Promise<CheckoutResponse> {
  const res = await fetch(`${API_BASE}/api/invoices/${encodeURIComponent(invoiceId)}`, {
    headers: { Authorization: `Bearer ${token}` },
  });
  if (!res.ok) throw new ApiError(res.status, await res.text());
  return res.json();
}
''',
    "frontend/CheckoutView.tsx": '''"use client";
/** Checkout UI component triggering payment requests. */

import { useState } from "react";
import { postCheckout, type CheckoutResponse } from "./apiClient";

const PLANS = ["starter", "team"] as const;

export default function CheckoutView({ token }: { token: string }) {
  const [result, setResult] = useState<CheckoutResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  async function buy(planId: string) {
    setError(null);
    try {
      setResult(await postCheckout(planId, token));
    } catch (err) {
      setError(err instanceof Error ? err.message : "Checkout failed");
    }
  }

  return (
    <section>
      {PLANS.map((plan) => (
        <button key={plan} onClick={() => buy(plan)}>
          Buy {plan}
        </button>
      ))}
      {result && <p>Invoice {result.invoiceId}</p>}
      {error && <p role="alert">{error}</p>}
    </section>
  );
}
''',
}


@lru_cache(maxsize=1)
def _sample_graph() -> GraphPayload:
    nodes, edges, cycles = build_graph(SAMPLE_FILES)
    return GraphPayload(
        source_type="sample",
        repo_name=SAMPLE_REPO_NAME,
        truncated=False,
        truncation_notice=None,
        nodes=nodes,
        edges=edges,
        cycles=cycles,
        ingestion="sample",
    )


def get_sample_graph() -> GraphPayload:
    """Parsed sample graph. Built once per process (a few ms), then copied so callers can't mutate the cache."""
    return _sample_graph().model_copy(deep=True)
