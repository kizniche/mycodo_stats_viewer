FROM python:3.13.13-slim-trixie

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1

WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY . .

# Run as an unprivileged user, not root. /data holds the stored copy of the
# page data (store.py), in a Docker volume.
RUN useradd --system --uid 10001 --no-create-home viewer \
    && mkdir /data && chown viewer /data
USER viewer

EXPOSE 5000

# One worker: there's a single user. The timeout allows the first page load,
# which reads the whole history into the stored copy.
CMD ["gunicorn", "--bind", "0.0.0.0:5000", "--workers", "1", "--threads", "4", "--timeout", "600", "--log-level", "info", "--no-control-socket", "app:app"]
