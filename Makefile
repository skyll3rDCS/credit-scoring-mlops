PYTHON = .venv/bin/python
export PYTHONPATH = src
export MPLCONFIGDIR = $(CURDIR)/.mplconfig

.PHONY: install lint test dvc report dashboards rules compose-up compose-down smoke kind manifests tf-validate

install:
	python3.11 -m venv .venv
	$(PYTHON) -m pip install -r requirements/dev.txt

lint:
	$(PYTHON) -m black --check src tests scripts airflow loadtest
	$(PYTHON) -m flake8 src tests scripts airflow loadtest
	$(PYTHON) -m bandit -r src scripts airflow -ll -q

test:
	$(PYTHON) -m pytest -q tests

dvc:
	dvc repro

report:
	$(PYTHON) -m credit_scoring.optimization.report

dashboards:
	$(PYTHON) scripts/build_dashboards.py

rules:
	$(PYTHON) scripts/render_prometheus_rules.py

manifests:
	kubectl kustomize deployment/kubernetes/overlays/production > /dev/null
	kubectl kustomize deployment/kubernetes/overlays/staging > /dev/null
	kubectl kustomize deployment/kubernetes/overlays/local > /dev/null

tf-validate:
	terraform fmt -check -recursive infrastructure
	@for dir in infrastructure/bootstrap infrastructure/environments/staging infrastructure/environments/production; do \
		terraform -chdir=$$dir init -backend=false >/dev/null && terraform -chdir=$$dir validate; \
	done

compose-up:
	docker compose up -d --build

compose-down:
	docker compose down

smoke:
	$(PYTHON) scripts/smoke_test.py --url http://localhost:8000

kind:
	.tools/kind create cluster --config deployment/kubernetes/overlays/local/kind.yaml
	.tools/kind load docker-image credit-scoring-api:local credit-scoring-frontend:local
	kubectl apply -k deployment/kubernetes/overlays/local
