from fastapi import FastAPI
from app.core.config import settings

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="النواة التقنية الأولية للمرصد الوطني للسوق الجزائرية",
)

@app.get("/health", tags=["System"])
def health_check():
    return {"success": True, "data": {"status": "ok"}, "meta": {"version": "v1"}}

@app.get("/", tags=["System"])
def root():
    return {
        "name": settings.app_name,
        "message": "مرحباً بك في النواة التقنية للمرصد",
        "docs": "/docs",
    }
