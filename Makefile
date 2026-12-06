IMAGE := yubi-portfolio

.PHONY: run build test lint bench adversary overfit local

build:
	docker build -t $(IMAGE) .

# tests first, then the full 2-year simulation; reports land in ./out
run: build
	mkdir -p out
	docker run --rm -v "$(CURDIR)/out:/app/out" $(IMAGE)

test: build
	docker run --rm $(IMAGE) pytest -q

# ruff (style and common bugs) and mypy (types), installed in a throwaway container
lint: build
	docker run --rm -v "$(CURDIR):/app" $(IMAGE) sh -c "pip install -q -r requirements-lint.txt && ruff check . && mypy"

bench: build
	docker run --rm $(IMAGE) python -m portfolio.bench

# an opposing agent attacks the gate; an independent auditor checks the result
adversary: build
	docker run --rm $(IMAGE) python -m portfolio.adversary

# held-out market paths and random base weights: is the edge fitted to the dev seeds?
overfit: build
	docker run --rm $(IMAGE) python -m portfolio.overfit

local:
	PYTHONPATH=src python3 -m portfolio
