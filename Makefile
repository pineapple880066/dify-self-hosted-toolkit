.PHONY: test lint package compose-config

test:
	PYTHONPATH=services/mineru-adapter python -m pytest services/mineru-adapter/tests
	PYTHONPATH=services/skill-directory python -m pytest services/skill-directory/tests

lint:
	python -m ruff check services plugins tests

package:
	./scripts/package-plugins.sh

compose-config:
	docker compose config --quiet
