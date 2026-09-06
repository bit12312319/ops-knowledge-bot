FROM python:3.13-slim
WORKDIR /app
COPY metrics_exporter.py /app/metrics_exporter.py
EXPOSE 9600
CMD ["python", "/app/metrics_exporter.py"]
