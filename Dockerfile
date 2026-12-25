FROM python:3.12-slim
ENV PYTHONUNBUFFERED=1
WORKDIR /app
COPY pyproject.toml README.md ./
COPY src ./src
RUN pip install --no-cache-dir . \
    && useradd --system --uid 10001 app \
    && mkdir /data /backups \
    && chown app /data /backups \
    && rm -rf build src/*.egg-info
USER app
EXPOSE 8000
CMD ["python", "-m", "review_insights.web", "--host", "0.0.0.0", "--port", "8000", "--db", "/data/app.db", "--secure-cookies"]
