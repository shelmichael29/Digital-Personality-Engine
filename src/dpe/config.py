import os
from pathlib import Path


def db_path(override):
    return Path(override or os.environ.get("DPE_DB") or "./data/dpe.sqlite")
