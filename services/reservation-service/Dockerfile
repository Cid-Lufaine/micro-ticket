# Contexto: raíz del repositorio (necesita libs/ticketguard-common).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
WORKDIR /srv
COPY libs/ticketguard-common /tmp/common
RUN pip install --no-cache-dir --root-user-action=ignore -c /tmp/common/constraints.txt "/tmp/common[postgres,http]"     && rm -rf /tmp/common && useradd --system --uid 10001 app
COPY services/reservation-service/app app
USER app
EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=2s --retries=3 --start-period=20s   CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health/ready', timeout=2)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
