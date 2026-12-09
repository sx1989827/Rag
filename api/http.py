# app.py
import asyncio
import hashlib
import os
from concurrent.futures import ProcessPoolExecutor
from contextlib import asynccontextmanager
from dataclasses import asdict
from pathlib import Path

import aiofiles
import janus
from fastapi import FastAPI, Form, Request, WebSocket, UploadFile, HTTPException
from fastapi.encoders import jsonable_encoder
from fastapi.middleware.cors import CORSMiddleware
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocketDisconnect

from source.database import Database
from source.ingest import ingest_thread
from source.rag import Rag

BASE_DIR = Path(__file__).resolve().parent.parent
IMG_DIR = BASE_DIR / "img"
queue = janus.Queue(maxsize=10)
pool = ProcessPoolExecutor(max_workers=1, max_tasks_per_child=1)
@asynccontextmanager
async def lifespan(app: FastAPI):
    task= asyncio.create_task(ingest_thread(pool,queue))
    yield
    task.cancel()
    try:
        await task
        queue.shutdown()
        pool.shutdown()
    except asyncio.CancelledError:
        pass


app = FastAPI(title="Chat API", version="1.0.0",lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], allow_credentials=True,
    allow_methods=["*"], allow_headers=["*"],
)
app.mount("/static", StaticFiles(directory=IMG_DIR), name="static")
@app.get("/health")
def init():
    return "ok"

uploads_path = Path("./uploads")
uploads_path.mkdir(parents=True, exist_ok=True)
@app.post("/upload")
async def upload(file:UploadFile):
    database = Database()
    await database.connect()
    temp_path=uploads_path/(file.filename+".tmp")
    hasher = hashlib.sha256()
    async with aiofiles.open(temp_path, "wb") as f:
        while chunk := await file.read(1024 * 1024):
            hasher.update(chunk)
            await f.write(chunk)
    file_hash = hasher.hexdigest()
    file_hash_item = await database.query_book_item(file_hash)
    if file_hash_item:
        raise HTTPException(
            status_code=500,
            detail="Document already exists",
        )
    else:
        path = uploads_path/file.filename
        os.replace(temp_path, path)
        queue.async_q.put_nowait(str(path.resolve()))


@app.websocket("/ws/chat")
async def chat(ws: WebSocket):
    await ws.accept()

    rag = Rag()

    try:
        while True:
            query = await ws.receive_text()

            async for obj in rag.question(query):
                await ws.send_json(jsonable_encoder(obj))

    except WebSocketDisconnect:
        pass

    finally:
        print("RAG connection closed")


@app.get("/list_book")
async def list_book():
    database=Database()
    await database.connect()
    book_list=await database.list_book()
    return {
        "book_list":[{"path":item.path.split("/")[-1],"status":item.status,"id":item.id} for item in book_list],
        "wait_list":list(queue._queue)
    }

@app.delete("/remove_book")
async def remove_book(id:int):
    database=Database()
    await database.connect()
    await database.remove_book(id)