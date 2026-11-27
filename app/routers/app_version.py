from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.responses import FileResponse
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import require_release_admin
from app.core.rate_limit import limiter
from app.db import get_db
from app.models.app_release import AppRelease
from app.schemas.app_version import AppReleaseIn, AppReleaseOut, AppVersionOut, ReleaseFileOut
from app.storage import FileTooLargeError, InvalidReleaseError, release_path, save_release_package

router = APIRouter(tags=["app-version"])


@router.get("/app-version", response_model=AppVersionOut)
@limiter.limit("60/minute")
async def get_app_version(
    request: Request,
    platform: str = Query(...),
    current_version_code: int = Query(..., alias="currentVersionCode"),
    db: AsyncSession = Depends(get_db),
) -> AppVersionOut:
    release = await db.scalar(
        select(AppRelease)
        .where(AppRelease.platform == platform, AppRelease.is_active.is_(True))
        .order_by(AppRelease.version_code.desc())
        .limit(1)
    )
    if release is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="No release found for platform")

    return AppVersionOut(
        latest_version_code=release.version_code,
        latest_version_name=release.version_name,
        min_supported_version_code=release.min_supported_version_code,
        force_update=current_version_code < release.min_supported_version_code,
        download_url=release.download_url,
        release_notes=release.release_notes,
    )


@router.post("/app-releases", response_model=AppReleaseOut, status_code=status.HTTP_201_CREATED)
@limiter.limit("10/minute")
async def publish_app_release(
    request: Request,
    payload: AppReleaseIn,
    db: AsyncSession = Depends(get_db),
    _: None = Depends(require_release_admin),
) -> AppReleaseOut:
    """
    Registers a freshly published build so installed apps can discover it.

    Deactivates the platform's previous releases, keeping exactly one active row
    per platform: `GET /app-version` picks the highest active version_code, so
    leaving stale rows active would let an older build win after a rollback.
    """
    existing = await db.scalar(
        select(AppRelease).where(
            AppRelease.platform == payload.platform,
            AppRelease.version_code == payload.version_code,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Release {payload.version_code} already exists for {payload.platform}",
        )

    await db.execute(
        update(AppRelease)
        .where(AppRelease.platform == payload.platform, AppRelease.is_active.is_(True))
        .values(is_active=False)
    )

    release = AppRelease(
        platform=payload.platform,
        version_code=payload.version_code,
        version_name=payload.version_name,
        min_supported_version_code=payload.min_supported_version_code,
        download_url=payload.download_url,
        release_notes=payload.release_notes,
    )
    db.add(release)
    await db.commit()
    await db.refresh(release)

    return AppReleaseOut.model_validate(release)


@router.post("/app-releases/files", response_model=ReleaseFileOut, status_code=status.HTTP_201_CREATED)
@limiter.limit("10/minute")
async def upload_release_file(
    request: Request,
    file: UploadFile = File(...),
    _: None = Depends(require_release_admin),
) -> ReleaseFileOut:
    """Hosts the package that `downloadUrl` will point to."""
    try:
        filename = await save_release_package(file)
    except InvalidReleaseError as exc:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(exc)) from exc
    except FileTooLargeError as exc:
        raise HTTPException(status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE, detail=str(exc)) from exc
    except FileExistsError as exc:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"{exc} already exists") from exc

    return ReleaseFileOut(filename=filename)


@router.get("/app-releases/files/{filename}", response_class=FileResponse)
@limiter.limit("30/minute")
async def download_release_file(request: Request, filename: str) -> FileResponse:
    """Serves a package without credentials, since the phone's browser downloads it."""
    try:
        path = release_path(filename)
    except InvalidReleaseError as exc:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Release file not found") from exc
    if not path.is_file():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Release file not found")

    return FileResponse(path, media_type="application/vnd.android.package-archive", filename=filename)
