PLUGIN_NAME := theme_organizer
VERSION := $(shell sed -n 's/^version=//p' $(PLUGIN_NAME)/metadata.txt | head -n 1)
ZIP_NAME := $(PLUGIN_NAME)-$(VERSION).zip
PYTHON ?= $(firstword $(wildcard /Applications/QGIS-final-*.app/Contents/MacOS/python /Applications/QGIS.app/Contents/MacOS/python))
QGIS3_HOME ?= /Applications/QGIS 3-44.app/Contents/Frameworks
QGIS3_PYTHON ?= /Applications/QGIS 3-44.app/Contents/MacOS/python3.12

.PHONY: test test-qgis3 test-all lint format package clean

test:
	@test -n "$(PYTHON)" || { echo "Set PYTHON to your QGIS python executable"; exit 1; }
	QT_QPA_PLATFORM=offscreen PYTHONNOUSERSITE=1 HOME=/tmp QGIS_CUSTOM_CONFIG_PATH=/tmp/qgis_cfg_to_4 \
		"$(PYTHON)" -m unittest discover -s tests -v; \
	rc=$$?; rm -f symbology-style.db; exit $$rc

test-qgis3:
	QT_QPA_PLATFORM=offscreen PYTHONNOUSERSITE=1 HOME=/tmp QGIS_CUSTOM_CONFIG_PATH=/tmp/qgis_cfg_to_3 \
		PYTHONHOME="$(QGIS3_HOME)" "$(QGIS3_PYTHON)" -m unittest discover -s tests -v; \
	rc=$$?; rm -f symbology-style.db; exit $$rc

test-all: test test-qgis3

lint:
	ruff check theme_organizer tests
	ruff format --check theme_organizer tests

format:
	ruff check --fix theme_organizer tests
	ruff format theme_organizer tests

package:
	mkdir -p dist
	rm -f dist/$(ZIP_NAME)
	cp LICENSE "$(PLUGIN_NAME)/LICENSE" && \
	( zip -r "dist/$(ZIP_NAME)" "$(PLUGIN_NAME)" \
		-x "*/__pycache__/*" "*.pyc" "*.pyo" "*/.DS_Store" "*.DS_Store"; \
	  rc=$$?; rm -f "$(PLUGIN_NAME)/LICENSE"; exit $$rc )

clean:
	rm -rf dist .pytest_cache .ruff_cache symbology-style.db
	find . -name "__pycache__" -type d -exec rm -rf {} +
