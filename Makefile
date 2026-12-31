PYTHON ?= python3
POSTGRES_BIN ?=
EVAL_DIR ?= eval/reports
EVAL_REFERENCE ?=

.PHONY: test lint typecheck audit sbom eval eval-det eval-adv eval-terms demo up smoke
test:
	$(PYTHON) -m unittest discover -v

lint:
	$(PYTHON) -m ruff check .

typecheck:
	$(PYTHON) -m mypy

LOCKS = contract workflow dev
audit:
	for lock in $(LOCKS); do $(PYTHON) -m pip_audit --strict --require-hashes --disable-pip -r services/autoops/$$lock-requirements.lock || exit 1; done

sbom:
	mkdir -p "$(EVAL_DIR)"
	for lock in $(LOCKS); do $(PYTHON) -m pip_audit --require-hashes --disable-pip --format cyclonedx-json --output "$(EVAL_DIR)/sbom-$$lock.json" -r services/autoops/$$lock-requirements.lock || exit 1; done

eval: eval-det eval-adv eval-terms

eval-terms:
	$(PYTHON) -m eval.term_eval --split development --report "$(EVAL_DIR)/terms-development.json"

eval-det:
	$(PYTHON) -m eval.workflow_eval --suite dev --report "$(EVAL_DIR)/workflow-dev.json" $(EVAL_REFERENCE)

eval-adv:
	$(PYTHON) -m eval.workflow_eval --suite adversarial --report "$(EVAL_DIR)/workflow-adversarial.json"

up: demo

demo:
	$(PYTHON) -m scripts.demo_local --postgres-bin "$(POSTGRES_BIN)"

smoke:
	$(PYTHON) -m scripts.demo_local --postgres-bin "$(POSTGRES_BIN)" --smoke
