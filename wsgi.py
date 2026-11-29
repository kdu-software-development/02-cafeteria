from app import create_app
from database import seed_demo

app = create_app({"SESSION_COOKIE_SECURE": True})
seed_demo(app.config["DATABASE"])


@app.get("/healthz")
def health():
    return {"status": "ok"}
