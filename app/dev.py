import uvicorn


def main() -> None:
    """Shorthand for: uvicorn app.main:app --reload  (run with `uv run dev`)."""
    uvicorn.run("app.main:app", reload=True)
