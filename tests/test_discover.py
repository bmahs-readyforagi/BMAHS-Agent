from __future__ import annotations

import pytest

from bmahs.discover import discover_once
from bmahs.sim import SimulatedLight


@pytest.mark.asyncio
async def test_udp_discover_finds_sim() -> None:
    light = SimulatedLight(name="发现灯", device_id="discover-lamp", port=19541)
    await light.start()
    try:
        devices = await discover_once(
            agent_id="discover-test-ctl",
            wait=1.5,
            enable_bonjour=False,
        )
        assert any(d.id == "discover-lamp" for d in devices)
    finally:
        await light.close()
