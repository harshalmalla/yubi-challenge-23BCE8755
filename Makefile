IMAGE := yubi-portfolio

.PHONY: run build test bench adversary local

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

# an opposing agent attacks the gate; an independent auditor checks the result
adversary: build
	docker run --rm $(IMAGE) python -m portfolio.adversary

local:
	PYTHONPATH=src python3 -m portfolio
