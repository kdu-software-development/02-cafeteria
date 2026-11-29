import os

os.environ.setdefault("CAFETERIA_PUBLIC_URL", os.environ.get("RENDER_EXTERNAL_URL", ""))

from app import app
from init_db import create_database

app.config["SESSION_COOKIE_SECURE"] = True
create_database()


@app.get("/healthz")
def health():
    return {"status": "ok"}
