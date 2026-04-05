import asyncio
import logging

from bot import build_app
from storage import Storage
from monitor import monitor_loop

logging.basicConfig(level=logging.INFO)


async def main():
    storage = Storage()
    app = build_app()

    logging.info("Bot starting. Press Ctrl+C to stop.")
    
    async with app:
        # Initialize and start the app
        await app.initialize()
        await app.start()
        
        # Start the monitor background task
        monitor_task = asyncio.create_task(monitor_loop(storage, app))
        
        try:
            # Run polling
            await app.updater.start_polling(allowed_updates=["message", "callback_query"])
            # Keep the app running
            await asyncio.sleep(float("inf"))
        finally:
            monitor_task.cancel()
            try:
                await monitor_task
            except asyncio.CancelledError:
                pass
            await app.updater.stop_polling()
            await app.stop()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        logging.info("Shutting down...")
    