from fastapi import FastAPI


def create_app() -> FastAPI:
    app = FastAPI(title="Twiggy")

    @app.get("/api/health")
    async def health() -> dict[str, bool]:
        return {"ok": True}

    return app
