"""WSGI config for ask_my_notes project."""

import os
from pathlib import Path
from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ask_my_notes.settings")
application = get_wsgi_application()

# Run pending migrations on Vercel cold starts when using /tmp SQLite or auto-migrate
if os.getenv("VERCEL"):
    from django.core.management import call_command

    db_url = os.getenv("DATABASE_URL", "").strip()
    if db_url:
        if os.getenv("VERCEL_AUTO_MIGRATE", "true").lower() in ("true", "1", "yes"):
            call_command("migrate", "--noinput", verbosity=0)
    elif not Path("/tmp/db.sqlite3").exists():
        call_command("migrate", "--noinput", verbosity=0)

app = application
