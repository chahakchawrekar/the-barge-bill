FROM python:3.12-slim-bookworm@sha256:44cf1793efa7c7a476bb0f2cff81443f4a072c90c1cb127e2924933daa3e8c64
ENV PYTHONUNBUFFERED=1 PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=/app/src \
    STREAMLIT_BROWSER_GATHER_USAGE_STATS=false OMP_THREAD_LIMIT=1
RUN apt-get update && apt-get install -y --no-install-recommends tesseract-ocr=5.3.0-2 tesseract-ocr-eng=1:4.1.0-2 fonts-dejavu-core \
    && dpkg-query -W > /os-packages.txt && tesseract --list-langs | grep -x eng \
    && rm -rf /var/lib/apt/lists/* && useradd --create-home --uid 10001 reviewer
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN pip install --no-cache-dir uv==0.13.15 && uv sync --frozen --no-dev --no-cache --no-install-project
COPY src/ src/
COPY config/contracts.toml config/holidays.toml config/clients.toml config/
COPY app.py Dockerfile ./
RUN .venv/bin/python -c "from pathlib import Path; import streamlit; p=Path(streamlit.__file__).parent/'static/index.html'; t=p.read_text(); assert '<head>' in t; p.write_text(t.replace('<head>', '<head><meta name=robots content=noindex,nofollow,noarchive>'))"
USER reviewer
EXPOSE 8501
HEALTHCHECK --start-period=180s --interval=30s --timeout=10s CMD bash -ec 'exec 3<>/dev/tcp/127.0.0.1/${PORT:-8501}; printf "GET /_stcore/health HTTP/1.0\r\nHost: localhost\r\n\r\n" >&3; head -n 1 <&3 | grep -q " 200 "'
CMD [".venv/bin/python","-m","barge.release"]
