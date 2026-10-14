import os
from pathlib import Path
from pydantic import BaseModel

BASE_DIR = Path(__file__).resolve().parent.parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True, parents=True)

DB_PATH = DATA_DIR / "homelab.db"
COMPOSE_OUTPUT_DIR = DATA_DIR / "compose_stacks"
COMPOSE_OUTPUT_DIR.mkdir(exist_ok=True, parents=True)

class Settings(BaseModel):
    app_name: str = "HomeOrch Homelab Manager"
    version: str = "1.0.0"
    db_path: Path = DB_PATH
    compose_output_dir: Path = COMPOSE_OUTPUT_DIR
    cors_origins: list[str] = ["*"]

settings = Settings()
