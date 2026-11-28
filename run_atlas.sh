#!/usr/bin/env sh
# Start MANU Code Atlas (web server + worker) on http://127.0.0.1:8642
cd "$(dirname "$0")" && exec python3 manage.py atlas_serve "$@"
