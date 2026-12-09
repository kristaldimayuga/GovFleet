import pytest


@pytest.fixture(scope="session")
def django_db_setup(django_db_setup, django_db_blocker):
    """Start every test from an empty fleet.

    Migration 0003 adds the 20 sample vehicles to real databases; tests
    create exactly the vehicles they need, so counts stay predictable.
    The seeding itself is tested in reservations/tests/test_fleet_seed.py.
    """
    from reservations.models import Vehicle

    with django_db_blocker.unblock():
        Vehicle.objects.all().delete()
