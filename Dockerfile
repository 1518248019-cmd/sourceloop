# SourceLoop web app. Build: docker build -t sourceloop .
# Run:   docker run -p 8000:8000 --env-file .env -e HOST=0.0.0.0 sourceloop
FROM python:3.12-slim
WORKDIR /app
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 HOST=0.0.0.0 PORT=8000
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app.py report_export.py source_types.py ./
COPY templates ./templates
COPY examples ./examples
COPY eval/results/latest.json ./eval/results/latest.json
# One process on purpose: admission limits and the source cache live in memory (see README, "Scaling").
EXPOSE 8000
CMD ["python", "app.py"]
