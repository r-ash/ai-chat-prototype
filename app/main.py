from pathlib import Path

from fastapi import FastAPI
from fastapi.staticfiles import StaticFiles

from .chat.routes import router as chat_router

WEB_BUILD = Path(__file__).parent.parent / "web" / "dist"

app = FastAPI(title="HIV estimates chat prototype")
app.include_router(chat_router)

# The built chat UI (`npm run build` in web/). Mounted last so the API routes above win.
# In development, run the Vite dev server instead: it proxies /chat to this app.
if WEB_BUILD.is_dir():
    app.mount("/", StaticFiles(directory=WEB_BUILD, html=True), name="web")
