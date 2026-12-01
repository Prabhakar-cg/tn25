from django.apps import AppConfig
from django.db.models.signals import post_migrate


class CoreConfig(AppConfig):
    default_auto_field = "django.db.models.BigAutoField"
    name = "tn25.core"
    label = "core"

    def ready(self) -> None:
        from tn25.core import checks, rls  # noqa: F401 - checks register themselves

        # Runs after every migrate (including the test database), so new business tables are
        # always covered by row-level security without a hand-written migration.
        post_migrate.connect(rls.install_policies, dispatch_uid="tn25_rls_policies")
