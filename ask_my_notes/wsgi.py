"""WSGI config for ask_my_notes project."""

import os
from django.core.wsgi import get_wsgi_application

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "ask_my_notes.settings")
application = get_wsgi_application()
