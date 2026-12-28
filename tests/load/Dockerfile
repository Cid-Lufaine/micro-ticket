# Contexto: raíz del repositorio. Generador de carga: herramientas de scripts/ más Locust.
FROM python:3.12-slim@sha256:5b5fe805d367f8f5a359ded6ab2652b7f9a206453ee6ee789c0045ba6ec15016
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PYTHONPATH=/load:/scripts
WORKDIR /load
COPY libs/ticketguard-common /tmp/common
RUN pip install --no-cache-dir --root-user-action=ignore -c /tmp/common/constraints.txt "/tmp/common[test]" \
    && pip install --no-cache-dir --root-user-action=ignore locust==2.32.10 && rm -rf /tmp/common
