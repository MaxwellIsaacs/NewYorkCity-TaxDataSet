"""Landlord portfolio graph (entity resolution).

Reproduces the JustFix "Who Owns What" methodology over ``hpd_contacts`` with
a documented edge-pruning improvement (registered-agent / law-office business
addresses that chain unrelated landlords are excluded as an edge source). See
``etl.portfolio.rebuild`` for the entry point (``just rebuild-graph``).
"""
