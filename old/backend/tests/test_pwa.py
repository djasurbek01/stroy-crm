import json

from tests.helpers import register


def test_manifest_makes_the_app_installable(client):
    response = client.get("/manifest.webmanifest")
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("application/manifest+json")
    manifest = json.loads(response.text)
    assert manifest["display"] == "standalone" and manifest["lang"] == "ru" and manifest["start_url"] == "/#/home"
    sizes = {icon["sizes"] for icon in manifest["icons"]}
    assert {"192x192", "512x512"} <= sizes
    assert any(icon.get("purpose") == "maskable" for icon in manifest["icons"])
    for icon in manifest["icons"]:
        image = client.get(icon["src"])
        assert image.status_code == 200 and image.content[:8] == b"\x89PNG\r\n\x1a\n", icon["src"]
    assert 'rel="manifest"' in client.get("/").text


def test_service_worker_is_served_fresh_and_never_caches_api_data(client):
    response = client.get("/sw.js")
    assert response.status_code == 200 and "javascript" in response.headers["content-type"]
    assert response.headers["cache-control"] == "no-cache"
    source = response.text
    assert "request.method !== 'GET'" in source  # записи в кэш не лезут
    # кэшируется только оболочка: у ответов API в списке нет ни одного пути данных
    shell = source[source.index("const isShell"):source.index("const isPublicPage")]
    for api_path in ("/deals", "/documents", "/payments", "/auth", "/home", "/audit", "/trash"):
        assert f"'{api_path}" not in shell, api_path


def test_static_files_are_revalidated_but_api_answers_are_never_stored(client):
    for path in ("/", "/js/app.js", "/style.css", "/manifest.webmanifest", "/icons/icon-192.png"):
        assert client.get(path).headers["cache-control"] == "no-cache", path
    register(client)
    for path in ("/auth/me", "/home", "/deals", "/documents", "/audit", "/ai/status", "/company"):
        response = client.get(path)
        assert response.headers["cache-control"] == "no-store", path


def test_uploaded_documents_are_not_cacheable_by_the_shell_rules(client):
    from tests.helpers import upload_document

    register(client)
    project = client.post("/projects", json={"name": "Дом"}).json()["id"]
    doc = upload_document(client, project).json()
    download = client.get(f"/documents/{doc['id']}/download")
    assert download.headers["cache-control"] == "no-store"


def test_shell_file_list_covers_the_app_and_excludes_public_pages(client):
    files = client.get("/shell-files").json()
    assert files[:3] == ["/", "/style.css", "/manifest.webmanifest"]
    assert "/js/app.js" in files and "/js/pages/deals.js" in files and "/js/offline.js" in files
    assert "/icons/icon-192.png" in files
    assert "/js/lead.js" not in files and "/js/offer.js" not in files  # публичные страницы в оболочку не входят
    for path in files:
        assert client.get(path).status_code == 200, path  # каждый файл из списка существует: addAll иначе упадёт целиком
