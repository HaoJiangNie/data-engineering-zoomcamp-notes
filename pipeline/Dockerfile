FROM python:3.13.11-slim

WORKDIR /code
ENV PATH="/code/.venv/bin:$PATH" \
    UV_DEFAULT_INDEX="https://pypi.tuna.tsinghua.edu.cn/simple"

RUN pip install --no-cache-dir uv -i "$UV_DEFAULT_INDEX"

COPY pyproject.toml .python-version uv.lock ./
RUN uv sync --frozen --no-dev --default-index "$UV_DEFAULT_INDEX"

COPY ingest_data.py .

ENTRYPOINT ["uv", "run", "--no-sync", "python", "ingest_data.py"]
