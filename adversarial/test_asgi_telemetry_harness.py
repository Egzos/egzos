# Copyright 2026 Ali Sasanian
# SPDX-License-Identifier: LicenseRef-PolyForm-Strict-1.0.0
"""A bare ASGI round trip through `starlette.testclient.TestClient` (#589).

The nightly sweep's dependency resolution let `fastapi`'s bundled native OpenTelemetry ASGI hook
(`fastapi.telemetry._asgi.NativeTelemetry`) land next to an `opentelemetry-api` release whose
`get_logger()` no longer accepts the positional arguments that hook passes. The hook fires on every
request before it reaches application code, so the resulting `TypeError` was indistinguishable from
a real assertion failure in any of the ~40% of the suite that drives a FastAPI app through
`TestClient` — masking whatever those tests actually cover, including confirm-gate freshness,
body-size enforcement, provider-id ambiguity and MCP escaping.

This test is deliberately isolated from egzos's own application code: a bare `FastAPI()` app with
one route proves (or disproves) the harness itself, independent of any product route's behavior.
`pyproject.toml`'s dependency floor is a1p-planner's shared-file territory, outside
`adversarial/**` — the fix PR there flips this marker (adversarial/README.md's xfail pattern).
"""

import pytest


@pytest.mark.adversarial
@pytest.mark.xfail_finding
@pytest.mark.xfail(reason="fastapi/opentelemetry version mismatch — see issue #589", strict=True)
def test_a_bare_testclient_request_round_trips():
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    app = FastAPI()

    @app.get("/ping")
    def ping():
        return {"ok": True}

    client = TestClient(app)
    response = client.get("/ping")

    assert response.status_code == 200
    assert response.json() == {"ok": True}
