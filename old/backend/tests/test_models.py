from app.models import Counterparty, Organization, Project, User


def test_create_and_read_entities(session_factory):
    with session_factory() as db:
        org = Organization(name="Стройка А")
        db.add(org)
        db.flush()
        db.add(User(organization_id=org.id, email="a@x.ru", password_hash="h", name="Иван", role="owner"))
        db.add(Project(organization_id=org.id, name="Дом на Ленина", address="Екб"))
        db.add(Counterparty(organization_id=org.id, name="ООО Кирпич", kind="supplier"))
        db.commit()

        assert org.plan == "start"
        project = db.query(Project).one()
        assert project.status == "planning"
        assert db.query(Counterparty).one().kind == "supplier"
