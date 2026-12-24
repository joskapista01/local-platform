"""Paths and connections. The defaults are those of the pod in runbooks.yaml."""
import os
from pathlib import Path

CORPUS = Path(os.environ.get("CORPUS", "/corpus"))
MODELS = Path(os.environ.get("MODELS", "/cache/models"))
INDEXER = os.environ.get("INDEXER_DSN", "host=/var/run/postgresql dbname=postgres user=indexer")
READER = os.environ.get("READER_DSN", "host=/var/run/postgresql dbname=postgres user=reader")
