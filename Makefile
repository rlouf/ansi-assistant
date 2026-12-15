PYTHON ?= python3
export PYTHONPATH := $(CURDIR)/src

.PHONY: test demo build export test-runtime test-browser

demo:
	./ansi-assistant

test:
	$(PYTHON) -m unittest discover -s tests -v

test-runtime:
	$(PYTHON) tests/runtime_smoke.py -v

test-browser: export
	$(PYTHON) tests/browser_smoke.py -v

export:
	mkdir -p dist
	./ansi-assistant export > dist/ansi-assistant.html

build: export
	uv build
