"""Hosted entry point. Require Supabase and prevent demo login."""
import os
from pathlib import Path

for name in ("SUPABASE_URL", "SUPABASE_PUBLISHABLE_KEY", "SITEWISE_DATABASE_URL"):
    if not os.environ.get(name, "").strip():
        raise RuntimeError(f"Set {name} in Render Environment")
os.environ["SITEWISE_AUTH"] = os.environ["SITEWISE_STORAGE"] = "supabase"
if not Path("web/out/index.html").is_file():
    raise RuntimeError("Upload the entire web/out folder")
from archive import app
