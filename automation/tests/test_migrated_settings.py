import asyncio

import api_server
import editorial_discovery
import editorial_runtime


def test_settings_response_allowlists_known_keys_and_masks_secrets():
    assert api_server._mask_ai_settings({
        "text_model": "model", "text_api_key": "secret", "image_api_key": "image-secret",
        "keys_vault": "vault-secret", "future_secret": "new-secret",
        "auto_publish_schedule_enabled": "true", "auto_publish_run_once": "true",
    }) == {"text_model": "model", "text_api_key": "********", "image_api_key": "********"}


def test_api_starts_and_cancels_publish_scheduler(monkeypatch):
    async def scenario():
        started = asyncio.Event()
        stopped = asyncio.Event()

        async def scheduler():
            started.set()
            try:
                await asyncio.Event().wait()
            finally:
                stopped.set()

        async def maintenance():
            await asyncio.Event().wait()

        monkeypatch.setattr(editorial_runtime, "activate", lambda: None)
        monkeypatch.setattr(editorial_discovery, "maintenance_loop", maintenance)
        monkeypatch.setattr(api_server, "publish_scheduler_loop", scheduler)
        monkeypatch.setenv("ENABLE_PUBLISH_SCHEDULER", "1")
        monkeypatch.delenv("ENABLE_STARTUP_DB_INIT", raising=False)
        monkeypatch.delenv("ENABLE_IN_APP_CACHE_WARM", raising=False)
        before = asyncio.all_tasks()
        try:
            api_server.on_startup()
            await asyncio.wait_for(started.wait(), timeout=2)
        finally:
            await api_server.on_shutdown()
            extra = asyncio.all_tasks() - before
            for task in extra:
                task.cancel()
            await asyncio.gather(*extra, return_exceptions=True)

        assert stopped.is_set()
        assert api_server.app.state.publish_scheduler_task is None
    asyncio.run(scenario())


def test_api_shutdown_without_task_is_safe():
    api_server.app.state.publish_scheduler_task = None
    asyncio.run(api_server.on_shutdown())


def test_api_shutdown_with_already_cancelled_task_is_safe():
    async def scenario():
        task = asyncio.create_task(asyncio.sleep(100))
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)
        api_server.app.state.publish_scheduler_task = task
        await api_server.on_shutdown()
        assert api_server.app.state.publish_scheduler_task is None
    asyncio.run(scenario())
