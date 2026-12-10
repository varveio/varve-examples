# Checks for the Nextflow example. Needs: pip install -r nextflow/requirements-dev.txt
# Set VARVE_BIN to a varve binary to run the end-to-end tests too.
PYTHON ?= python3

.PHONY: lint test

lint:
	$(PYTHON) -m ruff check .

test:
	$(PYTHON) -m pytest -q
