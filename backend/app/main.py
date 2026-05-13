from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .database import wait_and_init_db
from .routers import match, stats


@asynccontextmanager
async def lifespan(app: FastAPI):
    await wait_and_init_db()
    yield


app = FastAPI(title="Roseltorg Matching API", version="1.0.0", root_path="/api/backend", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://roseltorg.misis-team.ru",
        "http://localhost:3000",
    ],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(match.router)
app.include_router(stats.router)


@app.get("/health")
async def health():
    return {"status": "healthy"}
