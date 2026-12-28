PLUGIN_NAME := theme_organizer
VERSION := $(shell sed -n 's/^version=//p' $(PLUGIN_NAME)/metadata.txt)
ZIP_NAME := $(PLUGIN_NAME)-$(VERSION).zip
PYTHON ?= python3

.PHONY: test lint package clean

test:
	QT_QPA_PLATFORM=offscreen PYTHONNOUSERSITE=1 "$(PYTHON)" -m unittest discover -s tests -v

lint:
	ruff check theme_organizer tests && ruff format --check theme_organizer tests

package:
	mkdir -p dist
	rm -f dist/$(ZIP_NAME)
	zip -r dist/$(ZIP_NAME) $(PLUGIN_NAME) \
		-x "*/__pycache__/*" "*.pyc" "*.pyo" "*/.DS_Store" "*.DS_Store"

clean:
	rm -rf dist .pytest_cache .ruff_cache
	find . -name "__pycache__" -type d -exec rm -rf {} +
