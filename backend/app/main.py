"""FastAPI 入口。启动时自动建表并写入虚构演示资料。"""
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .config import get_settings
from .db import Base, engine
from .routers import auth, board, crew, direction, field, permits, review, simulator
from .seed import init_db

settings = get_settings()


@asynccontextmanager
async def lifespan(app: FastAPI):
    Base.metadata.create_all(bind=engine)
    init_db()
    yield


app = FastAPI(
    title=settings.app_name,
    version="1.0.0",
    description=(
        "高速养护占道作业申请、现场布控、人员进退场与通车确认协同 API。"
        "道路、入口、规则与控制设备均为虚构模拟，不连接真实交通设施。"
    ),
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=False,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth.router)
app.include_router(board.router)
app.include_router(permits.router)
app.include_router(field.router)
app.include_router(crew.router)
app.include_router(review.router)
app.include_router(simulator.router)
app.include_router(direction.router)


@app.get("/api/health", tags=["health"])
def health():
    return {"ok": True, "app": settings.app_name}
