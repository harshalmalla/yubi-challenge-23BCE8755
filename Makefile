IMAGE := yubi-portfolio

.PHONY: run build test local

build:
	docker build -t $(IMAGE) .

# tests first, then the full 2-year simulation; reports land in ./out
run: build
	mkdir -p out
	docker run --rm -v "$(CURDIR)/out:/app/out" $(IMAGE)

test: build
	docker run --rm $(IMAGE) pytest -q

local:
	PYTHONPATH=src python3 -m portfolio
