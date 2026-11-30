FROM python:3.14-slim

WORKDIR /srv
COPY backend/requirements.txt backend/requirements-pg.txt ./
RUN pip install --no-cache-dir --only-binary=:all: -r requirements-pg.txt

COPY backend/app ./app
COPY backend/migrations ./migrations
COPY backend/alembic.ini .

ENV STROY_STORAGE=/data/storage
VOLUME ["/data"]
EXPOSE 8000
CMD ["sh", "-c", "alembic upgrade head && uvicorn app.main:app --host 0.0.0.0 --port 8000"]
