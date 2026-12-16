FROM python:3.12-slim
WORKDIR /app
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt
COPY detail_reader.py detail.py summary.py finance-display-names.json ./
RUN chmod 0644 detail_reader.py detail.py summary.py finance-display-names.json
USER 65532:65532
RUN python -c "import detail_reader"
CMD ["sh","-c","exec gunicorn --bind 0.0.0.0:${PORT:-8080} --workers 1 --timeout 15 'detail_reader:create_app()'"]
