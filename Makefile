.PHONY: install dev web run test eval eval-live lint typecheck tf-validate deploy-agent-engine

install:
	uv pip install -e ".[dev,gcp]"

dev:
	uv sync --all-extras

web:
	adk web .

run:
	adk run travel_concierge

cli:
	python -m travel_concierge.cli

test:
	pytest tests/

eval:
	python -m eval.run_evaluation

eval-live:
	adk eval travel_concierge eval/datasets/family_concierge.evalset.json --config_file_path=eval/eval_config.json

lint:
	ruff check travel_concierge tests eval deployment

typecheck:
	mypy travel_concierge

tf-validate:
	terraform -chdir=infra/terraform fmt -check -recursive
	terraform -chdir=infra/terraform init -backend=false
	terraform -chdir=infra/terraform validate

deploy-agent-engine:
	python deployment/deploy_agent_engine.py
