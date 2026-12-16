FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY events.py main.py summary.py detail.py finance-display-names.json ./
RUN chmod 0644 events.py main.py summary.py detail.py finance-display-names.json
USER 65532:65532
RUN python -c "import events, main"
CMD ["sh","-c","exec gunicorn --bind 0.0.0.0:${PORT:-8080} --workers 1 --threads 1 --timeout 100 'events:create_app()'"]
