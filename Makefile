export ANSIBLE_CONFIG := $(CURDIR)/ansible/ansible.cfg
export LIMIT VERSION DELETE DELETE_HOST VAULT
INVENTORY ?= ansible/inventory.yml
export INVENTORY

OPERATIONS := plan precheck backup verify stage upgrade downgrade clean-flash
.PHONY: help $(OPERATIONS) verify_mlag test integration lint syntax

help:
	@echo 'make plan|precheck|backup|verify [LIMIT=host_or_group] [VERSION=release]'
	@echo 'make stage|upgrade|downgrade LIMIT=host_or_group VERSION=release'
	@echo 'make clean-flash LIMIT=host VERSION=protected_release [DELETE=old.swi DELETE_HOST=host]'
	@echo 'Optional INVENTORY=path VAULT=encrypted_vars.yml'
	@echo 'make test | integration | syntax | lint'

$(OPERATIONS):
	@set -eu; \
	set -- ansible-playbook -i "$$INVENTORY" ansible/playbooks/eos_maintenance.yml -e "eos_operation=$@"; \
	if [ -n "$$LIMIT" ]; then set -- "$$@" --limit "$$LIMIT"; fi; \
	if [ -n "$$VERSION" ]; then set -- "$$@" -e "eos_version=$$VERSION"; fi; \
	if [ -n "$$DELETE" ]; then set -- "$$@" -e "eos_delete_image=$$DELETE"; fi; \
	if [ -n "$$DELETE_HOST" ]; then set -- "$$@" -e "eos_delete_host=$$DELETE_HOST"; fi; \
	if [ -n "$$VAULT" ]; then set -- "$$@" --ask-vault-pass -e "@$$VAULT"; fi; \
	exec "$$@"

verify_mlag: verify

test:
	python3 -m unittest discover -s tests -v

integration:
	python3 tests/integration.py

syntax:
	ansible-playbook --syntax-check ansible/playbooks/eos_maintenance.yml

lint: syntax
	yamllint .
	ansible-lint --offline ansible

.PHONY: report
export RUN
report:
	python3 tools/report.py "$$RUN"
