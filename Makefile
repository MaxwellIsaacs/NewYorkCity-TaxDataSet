.PHONY: help test catalog subsets tax-subsets tax-roll validate public-db

help:
	@echo "nyc-civic-data build targets:"
	@echo "  make test       Run test suite against pkg/nyc_civic and published datasets"
	@echo "  make validate   Validate schemas, invariants, and legal/privacy guardrails"
	@echo "  make tax-subsets Rebuild tax/sales extracts and stage-5 JSON from module3.sqlite"
	@echo "  make subsets    Rebuild all CSVs from a combined DB with the wml table (NYC_COMBINED_SQLITE)"
	@echo "  make tax-roll   Run full FY2026 NYC property tax roll ETL pipeline"
	@echo "  make public-db  Optional: write module3.public.sqlite without the owner column"

test:
	PYTHONPATH=pkg pytest -q tests

catalog:
	python3 etl/crossover/build_catalog.py

subsets:
	PYTHONPATH=pkg python3 etl/crossover/build_subsets.py

tax-subsets:
	PYTHONPATH=pkg python3 etl/crossover/build_subsets.py --sqlite module3.sqlite --only tax
	python3 etl/tax_roll/rebuild_from_sqlite.py --sqlite module3.sqlite

public-db:
	python3 etl/crossover/build_public_db.py --src module3.sqlite --out module3.public.sqlite

tax-roll:
	cd etl/tax_roll && python3 run_pipeline.py --fiscal-year fy2026 --stages all

validate:
	PYTHONPATH=pkg pytest -q tests
