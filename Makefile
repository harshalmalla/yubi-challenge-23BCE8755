IMAGE := yubi-portfolio

.PHONY: run build test bench local

build:
	docker build -t $(IMAGE) .

# tests first, then the full 2-year simulation; reports land in ./out
run: build
	mkdir -p out
	docker run --rm -v "$(CURDIR)/out:/app/out" $(IMAGE)

test: build
	docker run --rm $(IMAGE) pytest -q

bench: build
	docker run --rm $(IMAGE) python -m portfolio.bench

local:
	PYTHONPATH=src python3 -m portfolio
