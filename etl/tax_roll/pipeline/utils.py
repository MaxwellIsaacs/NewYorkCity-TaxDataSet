"""
Shared utility functions.
"""

import logging

logger = logging.getLogger("whopaystaxes")


def normalize_bbl(borough, block, lot) -> str:
    """Normalize BBL to a 10-character zero-padded string: {borough:1}{block:05d}{lot:04d}."""
    return f"{int(borough)}{int(block):05d}{int(lot):04d}"


def normalize_bble(bble: str) -> str:
    """Normalize a BBLE string (already concatenated) to 10-char zero-padded."""
    bble = str(bble).strip().strip('"')
    if len(bble) == 10:
        return bble
    # Try to parse as integer and re-pad
    return f"{int(bble):010d}"


def setup_logging(level=logging.INFO):
    """Configure logging for the pipeline."""
    logging.basicConfig(
        level=level,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    return logger
