import asyncio
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from unittest import TestCase

import httpx

from companion.main import app


class FrontendServingTests(TestCase):
    def test_unknown_api_is_json_404_not_spa_html(self):
        async def run():
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
                return await client.get("/api/route-not-implemented")
        response = asyncio.run(run())
        self.assertEqual(response.status_code, 404)
        self.assertIn("application/json", response.headers["content-type"])

    def test_acceptance_frontend_can_be_isolated_from_daily_build(self):
        with tempfile.TemporaryDirectory(prefix="shiguang-frontend-") as directory:
            expected = Path(directory).resolve()
            result = subprocess.run(
                [sys.executable, "-c", "from companion.common import FRONTEND_DIST; print(FRONTEND_DIST.resolve())"],
                env={**os.environ, "COMPANION_FRONTEND_DIST": str(expected), "PYTHONIOENCODING": "utf-8"},
                capture_output=True, text=True, encoding="utf-8", check=True,
            )
            self.assertEqual(Path(result.stdout.strip()), expected)
