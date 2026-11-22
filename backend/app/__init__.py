"""LegacyLens backend.

`backend/.env` is loaded here, before any submodule reads configuration at import time
(cache TTLs, provider keys), so values in the file and in the real environment behave the same.
Existing environment variables always win over the file.
"""

from dotenv import load_dotenv

load_dotenv()
