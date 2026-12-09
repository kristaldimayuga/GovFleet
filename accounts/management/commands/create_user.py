"""manage.py create_user kcdimayuga@dict.gov.ph [--scheduler] [--first-name KC --last-name Dimayuga]

Create a verified User (or Scheduler) account for project/demo addresses
that have no real inbox, and print a one-time link to set the password.
Real users can instead sign up on the login page and verify their email.
"""

from django.core.management.base import BaseCommand, CommandError

from accounts.models import Role
from accounts.services.account_service import AccountService
from accounts.services.exceptions import AccountError
from accounts.services.names import InvalidName, clean_name, set_name


class Command(BaseCommand):
    help = "Create a verified User account (firstnamelastname@agency.gov.ph)."

    def add_arguments(self, parser):
        parser.add_argument("email")
        parser.add_argument("--scheduler", action="store_true", help="Give the account the Scheduler role.")
        parser.add_argument("--first-name", default="", help="Shown to Admins and Schedulers on this person's requests.")
        parser.add_argument("--last-name", default="")

    def handle(self, *args, email, scheduler, first_name, last_name, **options):
        role = Role.SCHEDULER if scheduler else Role.USER
        if bool(first_name) != bool(last_name):
            raise CommandError("Give both --first-name and --last-name, or neither.")
        if first_name:
            try:
                clean_name(first_name, "First name")
                clean_name(last_name, "Last name")
            except InvalidName as exc:
                raise CommandError(str(exc)) from exc
        try:
            user, link = AccountService.provision_user(email, role=role)
        except AccountError as exc:
            raise CommandError(exc.message) from exc
        if first_name:
            set_name(user, first_name, last_name)
        self.stdout.write(self.style.SUCCESS(f"{role.label} ready: {user.email}"))
        self.stdout.write(
            "Open this one-time link to set the password (expires in about 1 hour, single use):"
        )
        self.stdout.write(link)
