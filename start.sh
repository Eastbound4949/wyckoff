#!/bin/bash
# Start worker (background) + Streamlit dashboard (foreground)
# Both share SQLite via Railway Volume at /data

set -e

echo "=== Wyckoff Intra-Day Paper Bot Starting ==="
echo "Starting bot worker in background..."
python -u worker.py &
WORKER_PID=$!
echo "Worker started (PID $WORKER_PID)"

echo "Starting Streamlit dashboard..."
exec streamlit run app.py \
    --server.port "${PORT:-8080}" \
    --server.address 0.0.0.0 \
    --server.headless true
