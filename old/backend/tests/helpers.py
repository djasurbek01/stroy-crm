from app.models import User
from app.security import hash_password


def register(client, email="a@x.ru", org_name="Стройка А", password="secret123", name="Иван"):
    return client.post(
        "/auth/register",
        json={"email": email, "password": password, "name": name, "org_name": org_name},
    )


def add_colleague(session_factory, owner_email="a@x.ru", email="b@x.ru", role="foreman"):
    """Добавляет второго сотрудника в организацию владельца (приглашений пока нет)."""
    with session_factory() as db:
        owner = db.query(User).filter(User.email == owner_email).one()
        colleague = User(
            organization_id=owner.organization_id,
            email=email,
            password_hash=hash_password("secret123"),
            name="Пётр",
            role=role,
        )
        db.add(colleague)
        db.commit()
        return colleague.id


def login(client, email, password="secret123"):
    return client.post("/auth/login", json={"email": email, "password": password})


def upload_document(client, project_id, title="Договор подряда", doc_type="contract",
                    filename="dogovor.pdf", content=b"%PDF-1.4 test", **extra):
    data = {"title": title, "doc_type": doc_type}
    data.update({k: str(v) for k, v in extra.items()})
    return client.post(
        f"/projects/{project_id}/documents",
        data=data,
        files={"file": (filename, content, "application/octet-stream")},
    )
