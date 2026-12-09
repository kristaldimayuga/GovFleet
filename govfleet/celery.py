"""Celery application for GovFleet's background jobs (Phase 4).

Start a worker and the scheduler from the project folder (two terminals):

    celery -A govfleet worker --pool=solo -l info   # --pool=solo on Windows
    celery -A govfleet beat -l info

Settings come from Django settings with the CELERY_ prefix; tasks are found
in each app's tasks.py.
"""

import os

from celery import Celery

os.environ.setdefault("DJANGO_SETTINGS_MODULE", "govfleet.settings")

app = Celery("govfleet")
app.config_from_object("django.conf:settings", namespace="CELERY")
app.autodiscover_tasks()
