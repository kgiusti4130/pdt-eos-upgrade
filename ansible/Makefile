# Keep a single set of targets and resolve paths from the repository root.
targets := $(or $(MAKECMDGOALS),help)
.PHONY: $(targets)
$(targets):
	@$(MAKE) --no-print-directory -C .. "$@"
