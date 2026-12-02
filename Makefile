.PHONY: install run dev web test lint docker
PORT ?= 8000

install:        ## one-time setup (venv, web UI, font, Blender check)
	./install.sh

run: web/dist/index.html  ## start the studio at http://localhost:$(PORT)
	.venv/bin/studio serve --port $(PORT)

dev:            ## API with auto-reload + Vite dev server on :5173
	.venv/bin/studio serve --port 8000 --reload & (cd web && npm run dev); kill %1

web web/dist/index.html: $(wildcard web/src/*) web/index.html
	cd web && npm run build --silent

test:
	.venv/bin/pytest -q

lint:
	.venv/bin/ruff format --check studio tests && .venv/bin/ruff check studio tests
	cd web && npm run typecheck --silent

docker:         ## build and start the container (Intel/AMD GPU via /dev/dri)
	mkdir -p projects .cache/models
	UID=$$(id -u) GID=$$(id -g) RENDER_GID=$$(stat -c %g /dev/dri/renderD128 2>/dev/null || echo 0) \
	  docker compose up --build
