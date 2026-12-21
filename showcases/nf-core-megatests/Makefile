# Shorthand for megatests/pipeline.py, which owns the stages and their order.
#   make help            the stages
#   make record WORK=work ITEMS=items.json BASE_HOME=base-home
# Settings: WORK, BASE_HOME, LISTING, ITEMS, REFERENCE, NAME, INPUTS, PYTHON, and VARVE_BIN in the environment.
PYTHON ?= python3
WORK   ?= work
HERE   := $(dir $(abspath $(lastword $(MAKEFILE_LIST))))
RUN     = $(PYTHON) $(HERE)megatests/pipeline.py
FLAGS   = --work $(WORK) $(if $(BASE_HOME),--base-home $(BASE_HOME)) $(if $(LISTING),--listing $(LISTING)) $(if $(ITEMS),--items $(ITEMS)) \
          $(if $(REFERENCE),--reference $(REFERENCE)) $(if $(NAME),--name $(NAME)) $(if $(INPUTS),--inputs $(INPUTS)) \
          $(if $(filter yes,$(DRY_RUN)),--dry-run) $(if $(filter yes,$(NO_EXPECT)),--no-expect)
STAGES  = plan items revise home analyze load check export compare manifest pack taxonomy record

.PHONY: help list fetch update lint test scan $(STAGES)

help:
	@$(RUN) --help

$(STAGES):
	$(RUN) $@ $(FLAGS)

# The two stages that read the bucket, which its owners pay for, need a yes.
list:
	$(RUN) list $(FLAGS) $(if $(filter yes,$(LIST)),--bill-the-owners)

fetch:
	$(RUN) fetch $(FLAGS) $(if $(filter yes,$(FETCH)),--bill-the-owners)

# DRY_RUN=yes prints what changed and what would be fetched. LIST=yes allows the new listing and the fetch.
update:
	$(RUN) update $(FLAGS) $(if $(filter yes,$(LIST)),--bill-the-owners)

lint:
	cd $(HERE) && $(PYTHON) -m ruff check .

test:
	cd $(HERE) && $(PYTHON) -m pytest -q tests

# Every tracked file of the repository, code and tests included. Deliberate look-alikes in tests
# and the patterns themselves are listed, with their counts, in scan-allow.tsv.
scan:
	cd $(HERE)../.. && git ls-files -z | xargs -0 $(PYTHON) $(HERE)megatests/scan.py --allow $(HERE)scan-allow.tsv
