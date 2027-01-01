# Docker Control Panel - project commands. Run `make` (or `make help`) for the list.

SHELL      := /bin/bash
.DEFAULT_GOAL := help

NAME       := docker-control-panel
VERSION    ?= 1.0.0
DIST       := dist
DEB        := $(DIST)/$(NAME)_$(VERSION)_all.deb
TARBALL    := $(DIST)/$(NAME)-$(VERSION).tar.gz
PIDFILE    := .docker-gui.pid
# the project's own venv (made by install.sh or `make venv`), else the system Python
PYTHON     ?= $(if $(wildcard .venv/bin/python),.venv/bin/python,python3)

.PHONY: help run start stop restart status venv install uninstall test bench lint legal \
        deb deb-check deb-install deb-remove tarball bundle release clean

help: ## Show this list
	@echo "Docker Control Panel - make targets (VERSION=$(VERSION))"
	@echo
	@grep -E '^[a-zA-Z_-]+:.*## ' $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "} {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

run: ## Run the app in the foreground
	$(PYTHON) docker_gui_modular.py

start: ## Run the app in the background (pid kept in .docker-gui.pid)
	@if [ -f $(PIDFILE) ] && kill -0 "$$(cat $(PIDFILE))" 2>/dev/null; then \
	    echo "Already running (pid $$(cat $(PIDFILE)))"; \
	else \
	    nohup $(PYTHON) docker_gui_modular.py >/dev/null 2>&1 & echo $$! > $(PIDFILE); \
	    echo "Started (pid $$(cat $(PIDFILE)))"; \
	fi

stop: ## Stop the app started by `make start`
	@if [ -f $(PIDFILE) ] && kill -0 "$$(cat $(PIDFILE))" 2>/dev/null; then \
	    kill "$$(cat $(PIDFILE))" && echo "Stopped (pid $$(cat $(PIDFILE)))"; \
	else \
	    echo "Not running (no live pid in $(PIDFILE)); an instance started another way is closed from its window."; \
	fi
	@rm -f $(PIDFILE)

restart: stop start ## Stop, then start in the background

status: ## Show whether the background app is running
	@if [ -f $(PIDFILE) ] && kill -0 "$$(cat $(PIDFILE))" 2>/dev/null; then \
	    echo "Running (pid $$(cat $(PIDFILE)))"; else echo "Not running"; fi

venv: ## Create/refresh .venv for development (no system packages, no menu entry)
	python3 -m venv .venv
	.venv/bin/python -m pip install --quiet --upgrade pip
	.venv/bin/python -m pip install --quiet -r requirements.txt

install: ## Install from source: system packages, Docker, .venv, menu entry (install.sh)
	./install.sh

uninstall: ## Remove the source install: menu entry, command, icon, .venv (uninstall.sh)
	./uninstall.sh

# a virtual screen, so no test window opens on the desktop; XMODIFIERS: see prepare_environment()
HIDDEN     := XMODIFIERS=@im=none xvfb-run -a -s "-screen 0 1920x1080x24"
NEED_XVFB  := command -v xvfb-run >/dev/null || { echo "The tests need a virtual screen: sudo apt install xvfb"; exit 1; }

test: ## Unit tests, in the background (needs the xvfb package, no Docker daemon)
	@$(NEED_XVFB)
	$(HIDDEN) $(PYTHON) -m unittest discover -s tests -t . -v

bench: ## Speed and memory of the app against limits, in the background
	@$(NEED_XVFB)
	$(HIDDEN) $(PYTHON) -m tests.benchmark

lint: ## ruff (pyflakes errors) + compileall
	ruff check .
	python3 -m compileall -q src docker_gui_modular.py

legal: ## Regenerate PRIVACY.md / TERMS.md from src/help/legal.py
	python3 -m src.help.legal

deb: ## Build dist/docker-control-panel_<VERSION>_all.deb (VERSION=x.y.z to override)
	packaging/deb/build.sh $(VERSION) $(DIST)

deb-check: deb ## Show the .deb's metadata and files; run lintian if installed
	dpkg-deb --info $(DEB)
	dpkg-deb --contents $(DEB)
	@if command -v lintian >/dev/null; then lintian $(DEB); else echo "(lintian not installed - skipped)"; fi

deb-install: deb ## Build and install the .deb with apt (sudo; pulls in dependencies)
	sudo apt install -y --reinstall ./$(DEB)

deb-remove: ## Remove the installed package (sudo); settings in ~/.docker-gui are kept
	sudo apt remove -y $(NAME)

tarball: ## Source bundle (with install.sh): dist/docker-control-panel-<VERSION>.tar.gz
	@mkdir -p $(DIST)
	git ls-files -z | tar --null -T - --transform 's,^,$(NAME)-$(VERSION)/,' -czf $(TARBALL)
	@echo $(TARBALL)

bundle: deb tarball ## Everything shippable (.deb + source tarball) in dist/

define RELEASE_NOTES
Debian / Ubuntu package. apt installs the dependencies; the first install needs network access to set up the Python environment.

    sudo apt install ./$(notdir $(DEB))

Remove it with: sudo apt remove $(NAME)  (settings in ~/.docker-gui are kept).
Verify the download: sha256sum -c $(notdir $(DEB)).sha256
endef
export RELEASE_NOTES

release: deb ## Publish v<VERSION> on GitHub with the .deb + checksum (gh; push your commits first)
	cd $(DIST) && sha256sum $(notdir $(DEB)) > $(notdir $(DEB)).sha256
	gh release create v$(VERSION) $(DEB) $(DEB).sha256 --title "Docker Control Panel $(VERSION)" --notes "$$RELEASE_NOTES" --target "$$(git rev-parse HEAD)"

clean: ## Delete build output (dist/), lint/test caches and the pid file
	rm -rf $(DIST) .ruff_cache .pytest_cache $(PIDFILE)
