# Imagem do CRM + pipeline + agendador
FROM python:3.12-slim

ENV PYTHONUNBUFFERED=1 \
    PYTHONIOENCODING=utf-8 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=America/Sao_Paulo

RUN apt-get update \
 && apt-get install -y --no-install-recommends tzdata \
 && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install -r requirements.txt

# O código também é montado do seu PC (volume ".:/app"), então atualizar arquivos não exige rebuild.
# A cópia abaixo deixa a imagem funcional mesmo sem a pasta montada.
COPY . .

ENV CRM_HOST=0.0.0.0 \
    CRM_PORTA_INTERNA=8000 \
    CRM_ABRIR=0
EXPOSE 8000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD python -c "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/', timeout=4).status == 200 else 1)"

CMD ["python", "crm.py"]
