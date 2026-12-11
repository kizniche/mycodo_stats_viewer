FROM python:3.13.13-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Run as an unprivileged user, not root
RUN useradd --system --uid 10001 --no-create-home viewer
USER viewer

EXPOSE 5000

# One worker: the pages are built from one query and there's a single user.
# The timeout allows long timeframes on a slow database.
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "4", "--timeout", "600", "--log-level", "info", "app:app"]
