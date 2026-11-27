import io
import re
import uuid
from pathlib import Path

from fastapi import UploadFile
from PIL import Image, UnidentifiedImageError

from app.config import settings


class InvalidImageError(Exception):
    pass


class FileTooLargeError(Exception):
    pass


class InvalidReleaseError(Exception):
    pass


RELEASE_NAME_PATTERN = re.compile(r"^maize-doctor-[0-9A-Za-z.]+-[0-9]+\.apk$")
_ZIP_SIGNATURE = b"PK\x03\x04"
_CHUNK_SIZE = 1024 * 1024


_EXTENSION_BY_FORMAT = {
    "JPEG": ".jpg",
    "PNG": ".png",
    "WEBP": ".webp",
    "GIF": ".gif",
    "BMP": ".bmp",
    "TIFF": ".tif",
}


def _extension_for(image_format: str | None) -> str:
    """
    Maps a PIL-detected image format to the extension the file is saved under.

    @param {str|None} image_format Format reported by PIL, never client-supplied.
    @returns {str} Lowercase extension including the leading dot.
    @throws {InvalidImageError} If PIL could not identify the format.
    """
    if not image_format:
        raise InvalidImageError("Uploaded file is not a valid image")
    return _EXTENSION_BY_FORMAT.get(image_format, f".{image_format.lower()}")


async def save_upload_image(upload: UploadFile, subdir: str) -> str:
    max_bytes = settings.max_upload_size_mb * 1024 * 1024
    if upload.size is not None and upload.size > max_bytes:
        raise FileTooLargeError(f"File exceeds {settings.max_upload_size_mb}MB limit")

    contents = await upload.read()
    if len(contents) > max_bytes:
        raise FileTooLargeError(f"File exceeds {settings.max_upload_size_mb}MB limit")

    try:
        with Image.open(io.BytesIO(contents)) as image:
            image_format = image.format
            image.verify()
    except (UnidentifiedImageError, OSError) as exc:
        raise InvalidImageError("Uploaded file is not a valid image") from exc

    filename = f"{uuid.uuid4()}{_extension_for(image_format)}"
    target_dir = Path(settings.upload_dir) / subdir
    target_dir.mkdir(parents=True, exist_ok=True)
    target_path = target_dir / filename
    target_path.write_bytes(contents)

    return str(target_path)


def release_path(filename: str) -> Path:
    """
    Resolves where a published package lives.

    The name pattern admits no separators, so the result cannot leave the releases directory.

    @param {str} filename Package file name.
    @returns {Path} Location of the package, which may not exist.
    @raises {InvalidReleaseError} If the name does not follow the release convention.
    """
    if not RELEASE_NAME_PATTERN.fullmatch(filename):
        raise InvalidReleaseError("Unexpected release file name")
    return Path(settings.upload_dir) / "releases" / filename


async def save_release_package(upload: UploadFile) -> str:
    """
    Stores an Android package without ever overwriting a published one.

    @param {UploadFile} upload Package sent by the release workflow.
    @returns {str} Stored file name.
    @raises {InvalidReleaseError} If the name or the content is not a package.
    @raises {FileTooLargeError} If it exceeds the configured limit.
    @raises {FileExistsError} If a package with that name is already published.
    """
    filename = upload.filename or ""
    target = release_path(filename)
    if target.exists():
        raise FileExistsError(filename)

    head = await upload.read(len(_ZIP_SIGNATURE))
    if head != _ZIP_SIGNATURE:
        raise InvalidReleaseError("Uploaded file is not an Android package")

    max_bytes = settings.max_release_size_mb * _CHUNK_SIZE
    target.parent.mkdir(parents=True, exist_ok=True)
    partial = target.with_name(f".{uuid.uuid4()}.part")
    try:
        written = len(head)
        with partial.open("wb") as handle:
            handle.write(head)
            while chunk := await upload.read(_CHUNK_SIZE):
                written += len(chunk)
                if written > max_bytes:
                    raise FileTooLargeError(f"File exceeds {settings.max_release_size_mb}MB limit")
                handle.write(chunk)
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)

    return filename
