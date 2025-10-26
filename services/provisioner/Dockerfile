FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    ca-certificates tzdata && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt

# Copy both programs
COPY app.py wrapper.py ./
COPY inventory.yaml /app/inventory.yaml
# Optional: non-root user
RUN useradd -r -u 10001 appuser && chown -R appuser /app
USER appuser

ENV PYTHONUNBUFFERED=1

# Default inventory location (can be overridden)
ENV INVENTORY_FILE=/app/inventory.yaml

# Make wrapper.py the entrypoint. CMD supplies the inventory path by default.
ENTRYPOINT ["python", "wrapper.py"]
CMD ["/app/inventory.yaml"]

