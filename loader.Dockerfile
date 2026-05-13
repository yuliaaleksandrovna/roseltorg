FROM python:3.11-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /bin/uv

WORKDIR /app

RUN uv pip install --system psycopg2-binary pandas

COPY load_dataset.py .

CMD ["python", "load_dataset.py"]
