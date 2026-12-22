from fastapi import FastAPI
from app.core.config import settings
from app.core.rate_limit import AuthRateLimitMiddleware
from app.db.session import engine, Base
from app import models
from app.api.routes.products import router as catalog_router
from app.api.routes.variants import router as variants_router
from app.api.routes.batches import router as traceability_router
from app.api.routes.organizations import router as organizations_router
from app.api.routes.accreditations import router as accreditations_router
from app.api.routes.auth import router as auth_router
from app.api.routes.admin_reviews import router as admin_reviews_router
from app.api.routes.account_recovery import router as account_recovery_router

app = FastAPI(
    title=settings.app_name,
    version="0.1.0",
    description="المرصد الوطني للسوق الجزائرية"
)
app.add_middleware(AuthRateLimitMiddleware, limit=settings.auth_rate_limit, window_seconds=60)


@app.on_event("startup")
def create_database_tables():
    Base.metadata.create_all(bind=engine)


app.include_router(catalog_router)
app.include_router(variants_router)
app.include_router(traceability_router)
app.include_router(organizations_router)
app.include_router(accreditations_router)
app.include_router(auth_router)
app.include_router(admin_reviews_router)
app.include_router(account_recovery_router)


@app.get("/health", tags=["System"])
def health_check():
    return {
        "success": True,
        "data": {"status": "ok"},
        "meta": {"version": "v1"}
    }


@app.get("/", tags=["System"])
def root():
    return {
        "name": settings.app_name,
        "message": "مرحبا بك في النواة التقنية للمرصد الوطني للسوق الجزائرية",
        "docs": "/docs"
    }
