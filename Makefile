###########################################
# Run Arista EOS maintenance playbooks    #
###########################################
.DEFAULT_GOAL := help

export ANSIBLE_CONFIG := $(CURDIR)/ansible/ansible.cfg
export LIMIT VERSION DELETE DELETE_HOST VAULT RUN
INVENTORY ?= ansible/inventory.yml
export INVENTORY

OPERATIONS := plan precheck backup verify stage upgrade downgrade clean-flash
PLAYBOOK = ansible-playbook -i "$$INVENTORY" \
	$(if $(LIMIT),--limit "$$LIMIT") \
	$(if $(VAULT),--ask-vault-pass -e "@$$VAULT")
MAINTENANCE_ARGS = $(if $(VERSION),-e "eos_version=$$VERSION") \
	$(if $(DELETE),-e "eos_delete_image=$$DELETE") \
	$(if $(DELETE_HOST),-e "eos_delete_host=$$DELETE_HOST")

.PHONY: help $(OPERATIONS) facts snapshot check verify_mlag report build test integration lint syntax

help: ## Show this menu
	@printf '%s\n' 'make <target> [LIMIT=host_or_group] [VERSION=release]' \
		'Optional INVENTORY=path and VAULT=encrypted_vars.yml'
	@color=0; if test -t 1 && test -z "$$NO_COLOR"; then color=1; fi; \
	awk -v color="$$color" '\
		BEGIN { FS = ":.*## "; if (color) { cyan = "\033[36m"; reset = "\033[0m" } } \
		/^##@ / { printf "\n%s\n", substr($$0, 5) } \
		/^[[:alnum:]_-]+:.*## / { printf "  %s%-16s%s %s\n", cyan, $$1, reset, $$2 }' $(MAKEFILE_LIST)

##@ Inspect and back up switches
facts: ## Show hostname, model, serial number and EOS version
	@$(PLAYBOOK) ansible/playbooks/eos_facts.yml

plan: ## Preview the selected switches and proposed changes
precheck: ## Check health and validate the release when VERSION is set
check: precheck ## Run pre-upgrade checks (alias for precheck)
backup: ## Save and verify configurations and capture network state
snapshot: backup ## Capture configs and operational state (alias for backup)
verify: ## Check live switch, MLAG and routing health
verify_mlag: verify ## Run verify for the selected peers

##@ Maintain EOS
stage: ## Copy and verify images without reloading (LIMIT and VERSION required)
upgrade: ## Upgrade one switch at a time (LIMIT and VERSION required)
downgrade: ## Roll back one switch at a time (LIMIT and VERSION required)
clean-flash: ## Preview cleanup with LIMIT and VERSION. Select DELETE and DELETE_HOST to remove one image.

$(OPERATIONS):
	@$(PLAYBOOK) ansible/playbooks/eos_maintenance.yml -e "eos_operation=$@" $(MAINTENANCE_ARGS)

##@ Reports and development
report: ## Regenerate reports from a saved run (RUN=artifacts/<run>)
	@test -n "$$RUN" || { echo 'Usage: make report RUN=artifacts/<run>' >&2; exit 2; }
	python3 tools/report.py "$$RUN"

build: ## Build the development container on the Docker host
	docker compose -f .devcontainer/docker-compose.yml build

test: ## Run offline unit tests
	python3 -m unittest discover -s tests -v

integration: ## Run Ansible against simulated switches
	python3 tests/integration.py

syntax: ## Check both playbooks without contacting switches
	ansible-playbook --syntax-check ansible/playbooks/eos_maintenance.yml ansible/playbooks/eos_facts.yml

lint: syntax ## Check playbook syntax and lint YAML and Ansible
	yamllint .
	ansible-lint --offline ansible
