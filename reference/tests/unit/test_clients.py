"""Outbound httpx2 client tests using MockTransport, including path-traversal encoding."""

import httpx2
import pytest
from pydantic import ValidationError

from refsvc.clients import HttpTaxQuoteClient
from refsvc.config import Settings


async def test_http_tax_client_validates_response_via_mock_transport():
    def handler(request: httpx2.Request) -> httpx2.Response:
        assert request.url.path == "/tax/cust-9"
        return httpx2.Response(200, json={"tax_bps": 725})

    client = HttpTaxQuoteClient(Settings(), transport=httpx2.MockTransport(handler))
    try:
        quote = await client.quote_tax_bps("cust-9")
        assert quote == 725
    finally:
        await client.aclose()


async def test_http_tax_client_url_encodes_untrusted_customer_id():
    seen_paths: list[str] = []

    def handler(request: httpx2.Request) -> httpx2.Response:
        seen_paths.append(request.url.raw_path.decode("ascii"))
        return httpx2.Response(200, json={"tax_bps": 500})

    client = HttpTaxQuoteClient(Settings(), transport=httpx2.MockTransport(handler))
    try:
        quote = await client.quote_tax_bps("../admin/bypass?x=1")
        assert quote == 500
    finally:
        await client.aclose()

    assert seen_paths == ["/tax/..%2Fadmin%2Fbypass%3Fx%3D1"]


async def test_http_tax_client_rejects_malformed_payload():
    def handler(_request: httpx2.Request) -> httpx2.Response:
        return httpx2.Response(200, json={"tax_bps": 99_999})

    client = HttpTaxQuoteClient(Settings(), transport=httpx2.MockTransport(handler))
    try:
        with pytest.raises(ValidationError):
            await client.quote_tax_bps("cust-9")
    finally:
        await client.aclose()
