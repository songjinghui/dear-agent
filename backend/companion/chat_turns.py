"""In-process ownership of active model turns, including user-requested cancellation."""

import asyncio


_active_turns: dict[str, asyncio.Task] = {}


def register_active_turn(session_id: str, task: asyncio.Task) -> bool:
    """Register one running model turn per session without replacing another turn."""
    existing = _active_turns.get(session_id)
    if existing is not None and not existing.done() and existing is not task:
        return False
    _active_turns[session_id] = task
    task.add_done_callback(lambda finished: clear_active_turn(session_id, finished))
    return True


def clear_active_turn(session_id: str, task: asyncio.Task) -> None:
    """Forget only the exact task that owns a session's active turn."""
    if _active_turns.get(session_id) is task:
        _active_turns.pop(session_id, None)


def has_active_turn(session_id: str) -> bool:
    task = _active_turns.get(session_id)
    if task is None:
        return False
    if task.done():
        clear_active_turn(session_id, task)
        return False
    return True


async def interrupt_active_turn(session_id: str) -> bool:
    """Cancel a running turn and wait briefly until it releases the session."""
    task = _active_turns.get(session_id)
    if task is None or task.done():
        if task is not None:
            clear_active_turn(session_id, task)
        return False
    task.cancel()
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=5)
    except (asyncio.CancelledError, TimeoutError):
        pass
    return True
