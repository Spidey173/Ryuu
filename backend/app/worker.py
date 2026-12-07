import asyncio
import signal

from app.core.config import settings
from app.core.observability import configure_logging
from app.services.indexing_service import run_indexing_worker_loop


async def main() -> None:
    configure_logging(settings.LOG_LEVEL)
    settings.validate_production_settings()
    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass
    await run_indexing_worker_loop(stop_event)


if __name__ == "__main__":
    asyncio.run(main())
