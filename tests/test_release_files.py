import pytest

from app.config import settings

ADMIN_TOKEN = "test-release-token"
APK_NAME = "maize-doctor-1.4.0-12.apk"
APK_BYTES = b"PK\x03\x04" + b"contenido-del-apk" * 64


@pytest.fixture(autouse=True)
def release_storage(monkeypatch, tmp_path):
    monkeypatch.setattr(settings, "release_admin_token", ADMIN_TOKEN)
    monkeypatch.setattr(settings, "upload_dir", str(tmp_path))
    return tmp_path


async def upload(client, name=APK_NAME, content=APK_BYTES, token=ADMIN_TOKEN):
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    return await client.post(
        "/app-releases/files",
        files={"file": (name, content, "application/vnd.android.package-archive")},
        headers=headers,
    )


@pytest.mark.asyncio
async def test_uploaded_apk_is_downloadable_without_credentials(client):
    created = await upload(client)

    assert created.status_code == 201
    assert created.json() == {"filename": APK_NAME}

    downloaded = await client.get(f"/app-releases/files/{APK_NAME}")

    assert downloaded.status_code == 200
    assert downloaded.content == APK_BYTES
    assert downloaded.headers["content-type"] == "application/vnd.android.package-archive"
    assert APK_NAME in downloaded.headers["content-disposition"]


@pytest.mark.asyncio
async def test_upload_requires_the_admin_token(client, release_storage):
    response = await upload(client, token=None)

    assert response.status_code == 401
    assert not (release_storage / "releases").exists()


@pytest.mark.asyncio
async def test_upload_never_overwrites_a_published_file(client):
    await upload(client)

    again = await upload(client, content=b"PK\x03\x04otro")

    assert again.status_code == 409
    assert (await client.get(f"/app-releases/files/{APK_NAME}")).content == APK_BYTES


@pytest.mark.asyncio
@pytest.mark.parametrize("name", ["../escape.apk", "otro.apk", "maize-doctor-1.0.0-1.exe"])
async def test_upload_rejects_unexpected_names(client, name):
    response = await upload(client, name=name)

    assert response.status_code == 422


@pytest.mark.asyncio
async def test_upload_rejects_a_file_that_is_not_a_package(client, release_storage):
    response = await upload(client, content=b"<html>error</html>")

    assert response.status_code == 422
    assert list((release_storage / "releases").glob("*")) == []


@pytest.mark.asyncio
async def test_upload_enforces_the_size_limit(client, monkeypatch, release_storage):
    monkeypatch.setattr(settings, "max_release_size_mb", 1)

    response = await upload(client, content=b"PK\x03\x04" + b"0" * (2 * 1024 * 1024))

    assert response.status_code == 413
    assert list((release_storage / "releases").glob("*")) == []


@pytest.mark.asyncio
async def test_unknown_file_is_not_found(client):
    response = await client.get("/app-releases/files/maize-doctor-9.9.9-99.apk")

    assert response.status_code == 404
