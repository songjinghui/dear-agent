import asyncio
import unittest

from fastapi.testclient import TestClient

from companion.chat_turns import clear_active_turn, interrupt_active_turn, register_active_turn
from companion.main import app
from companion.session_routes import SessionInput, create_session
from tests.support import ApiFeatureTestCase


class ChatInterruptionTests(unittest.IsolatedAsyncioTestCase):
    async def test_interrupt_cancels_the_registered_model_turn(self) -> None:
        started = asyncio.Event()

        async def wait_for_model() -> None:
            task = asyncio.current_task()
            assert task is not None
            self.assertTrue(register_active_turn("queued-session", task))
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                clear_active_turn("queued-session", task)

        running = asyncio.create_task(wait_for_model())
        await started.wait()

        self.assertTrue(await interrupt_active_turn("queued-session"))
        with self.assertRaises(asyncio.CancelledError):
            await running

    async def test_interrupt_reports_false_when_no_turn_is_running(self) -> None:
        self.assertFalse(await interrupt_active_turn("no-active-turn"))


class ChatInterruptionRouteTests(ApiFeatureTestCase):
    def test_session_interrupt_endpoint_is_available_without_an_active_turn(self) -> None:
        session = create_session(SessionInput(title="可打断回复"))

        response = TestClient(app).post(f"/api/sessions/{session['id']}/interrupt")

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json(), {"interrupted": False})
