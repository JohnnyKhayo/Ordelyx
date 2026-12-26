
#!/usr/bin/env sh

set -e

echo "Waiting for PostgreSQL..."

python - <<'PY'
import os
import socket
import time

host = os.environ["DATABASE_HOST"]
port = int(os.environ.get("DATABASE_PORT", "5432"))

for attempt in range(30):
    try:
        with socket.create_connection((host, port), timeout=2):
            print("PostgreSQL is accepting connections.")
            break
    except OSError:
        print(f"Database not ready. Attempt {attempt + 1}/30")
        time.sleep(1)
else:
    raise RuntimeError("PostgreSQL connection timed out.")
PY

echo "Running database migrations..."
python manage.py migrate --noinput

echo "Collecting static files..."
python manage.py collectstatic --noinput

echo "Starting Ordelyx..."
exec "$@"