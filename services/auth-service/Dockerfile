# Contexto: raíz del repositorio (necesita libs/ticketguard-common).
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
# Argon2id pide 19 MiB por hash desde hilos: con el umbral fijo de mmap cada búfer vuelve al sistema al liberarse
# (con el umbral dinámico de glibc quedaba retenido en las arenas y el proceso llegaba a 384 MB, IMP-38).
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 MALLOC_MMAP_THRESHOLD_=1048576 MALLOC_ARENA_MAX=2
WORKDIR /srv
COPY libs/ticketguard-common /tmp/common
COPY services/auth-service/requirements.txt /tmp/requirements.txt
RUN pip install --no-cache-dir --root-user-action=ignore -c /tmp/common/constraints.txt "/tmp/common[postgres]" -r /tmp/requirements.txt \
    && rm -rf /tmp/common /tmp/requirements.txt && useradd --system --uid 10001 app
COPY services/auth-service/app app
USER app
EXPOSE 8000
HEALTHCHECK --interval=5s --timeout=2s --retries=3 --start-period=20s \
  CMD ["python", "-c", "import urllib.request as u; u.urlopen('http://127.0.0.1:8000/health/ready', timeout=2)"]
CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
