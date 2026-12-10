#!/bin/sh
# Lambda Web Adapter starts this and forwards HTTP requests to it.
exec python3 -m uvicorn main:app --no-access-log --host 127.0.0.1 --port "${PORT:-8100}"
