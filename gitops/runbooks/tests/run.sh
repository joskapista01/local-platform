#!/usr/bin/env bash
# Tests the search and measures how well it finds things. Needs Docker, and downloads about 150 MB the first time.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."

cache="${RUNBOOKS_CACHE:-$HOME/.cache/local-platform-runbooks}"
image="$(sed -n 's/^ *image: \(pgvector.*\)/\1/p' runbooks.yaml)"
mkdir -p "$cache"
version="$(python3 -c 'from rag.fetch import VERSION; print(VERSION)')"
python3 -c 'import sys; from pathlib import Path; from rag.fetch import install; install(Path(sys.argv[1]))' "$cache"

# Same roles and policies as in the cluster, but over TCP and without a login. tests/e2e.sh checks the login.
db="$(docker run -d --rm -p 127.0.0.1::5432 -e POSTGRES_HOST_AUTH_METHOD=trust \
  -v "$PWD/db/init.sql:/docker-entrypoint-initdb.d/init.sql:ro" "$image")"
trap 'docker stop -t 1 "$db" >/dev/null' EXIT
port="$(docker port "$db" 5432 | cut -d: -f2)"
export CORPUS="$PWD/corpus" MODELS="$cache/$version/models" PYTHONPATH="$cache/$version/packages${PYTHONPATH:+:$PYTHONPATH}"
export INDEXER_DSN="host=127.0.0.1 port=$port dbname=postgres user=indexer"
export READER_DSN="host=127.0.0.1 port=$port dbname=postgres user=reader"
for _ in {1..60}; do # the server that runs init.sql does not listen on TCP
  docker exec "$db" pg_isready -q -h 127.0.0.1 && break
  sleep 1
done

python3 -m pytest -q tests
python3 -m eval.retrieval --check "$@"
