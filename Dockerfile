# One image for three services: collector, api and detector.
FROM python:3.13-slim

ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1
WORKDIR /app

COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

COPY sysreport ./sysreport

# Do not run as root.
RUN useradd --uid 10001 --no-create-home app
USER app
