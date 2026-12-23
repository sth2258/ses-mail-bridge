FROM python:3.13-slim
LABEL org.opencontainers.image.title="ses-mail-bridge" \
      org.opencontainers.image.description="Deliver mail received by Amazon SES (S3 + SQS) to a local SMTP server" \
      org.opencontainers.image.licenses="MIT"
COPY requirements.txt /app/requirements.txt
RUN pip install --no-cache-dir -r /app/requirements.txt
COPY bridge.py /app/bridge.py
# Runs as any non-root user; 65534 (nobody) by default.
USER 65534:65534
EXPOSE 8080
HEALTHCHECK --interval=30s --timeout=5s --start-period=30s \
  CMD python -c "import urllib.request,sys;sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8080/healthz',timeout=4).status==200 else 1)"
CMD ["python", "-u", "/app/bridge.py"]
