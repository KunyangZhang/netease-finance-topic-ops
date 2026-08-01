"""选题编辑台启动入口：python run.py"""
import uvicorn

from app.config import get

if __name__ == "__main__":
    cfg = get()
    uvicorn.run(
        "app.main:app",
        host=cfg["site"]["host"],
        port=int(cfg["site"]["port"]),
        reload=False,
    )
