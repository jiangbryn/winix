"""Bound decompressed Winix and Cognito response bodies."""

import aiohttp


async def read_limited(response: aiohttp.ClientResponse) -> bytes:
    """One MiB covers normal account and device state responses."""
    body = bytearray()
    async for chunk in response.content.iter_chunked(16384):
        if len(body) + len(chunk) > 1024 * 1024:
            raise ValueError("Unexpected response size")
        body.extend(chunk)
    return bytes(body)
