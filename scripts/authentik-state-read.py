import hmac
import json
import os
import sys
from contextlib import redirect_stdout
from typing import Any

GRAFANA = "grafana"
DOMAIN_GATE = "sammasak-domain-gate"
FALLBACK_FLOW = "default-authentication-flow"


def outpost() -> dict[str, Any] | None:
    from authentik.outposts.apps import MANAGED_OUTPOST
    from authentik.outposts.models import Outpost

    row = Outpost.objects.filter(managed=MANAGED_OUTPOST).first()
    if row is None:
        return None
    return {
        "name": row.name,
        "managed": row.managed,
        "providers": sorted(p.name for p in row.providers.all()),
        "config_fields": sorted(row._config),
        "authentik_host": row._config.get("authentik_host"),
    }


def blueprints() -> list[dict[str, Any]]:
    from authentik.blueprints.models import BlueprintInstance

    return list(
        BlueprintInstance.objects.order_by("path", "name").values(
            "name", "path", "enabled", "status", "last_applied"
        )
    )


def grafana_provider() -> dict[str, Any] | None:
    from authentik.providers.oauth2.models import OAuth2Provider

    grafana = OAuth2Provider.objects.filter(name=GRAFANA).first()
    if grafana is None:
        return None
    configured = os.environ.get("GF_AUTH_GENERIC_OAUTH_CLIENT_ID")
    matches = (
        None
        if configured is None
        else hmac.compare_digest(grafana.client_id.encode(), configured.encode())
    )
    return {
        "name": grafana.name,
        "sub_mode": grafana.sub_mode,
        "client_type": grafana.client_type,
        "redirect_uris": [
            {
                "url": u.url,
                "matching_mode": str(u.matching_mode),
                "redirect_uri_type": str(u.redirect_uri_type),
            }
            for u in grafana.redirect_uris
        ],
        "property_mappings": sorted(m.name for m in grafana.property_mappings.all()),
        "client_id_matches_configured": matches,
    }


def domain_gate() -> dict[str, Any] | None:
    from authentik.providers.proxy.models import ProxyProvider

    return (
        ProxyProvider.objects.filter(name=DOMAIN_GATE)
        .values(
            "name",
            "mode",
            "external_host",
            "access_token_validity",
            "refresh_token_validity",
            "cookie_domain",
        )
        .first()
    )


def authentication_flow() -> dict[str, Any]:
    from authentik.brands.models import Brand
    from authentik.flows.models import FlowStageBinding, Stage

    brand = (
        Brand.objects.filter(default=True).select_related("flow_authentication").first()
    )
    flow = brand.flow_authentication if brand is not None else None
    slug = flow.slug if flow is not None else FALLBACK_FLOW
    bindings = []
    for b in FlowStageBinding.objects.filter(target__slug=slug).order_by("order"):
        stage = Stage.objects.get_subclass(pk=b.stage_id)
        bindings.append(
            {
                "flow": slug,
                "order": b.order,
                "stage": stage.name,
                "stage_type": type(stage).__name__,
            }
        )
    return {
        "brand_domain": brand.domain if brand is not None else None,
        "brand_flow": flow.slug if flow is not None else None,
        "slug": slug,
        "bindings": bindings,
    }


def stages() -> dict[str, list[dict[str, Any]]]:
    from authentik.stages.authenticator_validate.models import (
        AuthenticatorValidateStage,
    )
    from authentik.stages.identification.models import IdentificationStage
    from authentik.stages.password.models import PasswordStage
    from authentik.stages.user_login.models import UserLoginStage

    return {
        "login": list(
            UserLoginStage.objects.order_by("name").values(
                "name",
                "session_duration",
                "remember_me_offset",
                "remember_device",
                "terminate_other_sessions",
                "network_binding",
                "geoip_binding",
            )
        ),
        "mfa_validate": list(
            AuthenticatorValidateStage.objects.order_by("name").values(
                "name", "not_configured_action", "device_classes"
            )
        ),
        "identification": [
            {
                "name": s.name,
                "user_fields": s.user_fields,
                "passwordless_flow": s.passwordless_flow.slug
                if s.passwordless_flow
                else None,
            }
            for s in IdentificationStage.objects.order_by("name").select_related(
                "passwordless_flow"
            )
        ],
        "credential_check": list(
            PasswordStage.objects.order_by("name").values("name", "backends")
        ),
    }


def accounts() -> dict[str, Any]:
    from authentik.core.apps import Setup
    from authentik.core.models import Group, User

    admin = User.objects.filter(username="akadmin").first()
    return {
        "setup": Setup.get(),
        "akadmin": {
            "exists": admin is not None,
            "is_active": admin.is_active if admin is not None else None,
            "has_usable_password": admin.has_usable_password()
            if admin is not None
            else None,
        },
        "counts": {"users": User.objects.count(), "groups": Group.objects.count()},
    }


def read() -> dict[str, Any]:
    from django.db import connection

    with connection.cursor() as cursor:
        cursor.execute("SHOW default_transaction_read_only")
        (read_only,) = cursor.fetchone()
    if read_only != "on":
        raise SystemExit(
            "refusing to read: the database session is not read-only (PGOPTIONS)"
        )
    return {
        "read": "authentik-state",
        "read_only_session": True,
        "embedded_outpost": outpost(),
        "blueprints": blueprints(),
        "grafana": grafana_provider(),
        "domain_gate": domain_gate(),
        "authentication_flow": authentication_flow(),
        "stages": stages(),
        **accounts(),
    }


def main() -> None:
    os.environ.setdefault("DJANGO_SETTINGS_MODULE", "authentik.root.settings")
    with redirect_stdout(sys.stderr):
        import django

        django.setup()
        state = read()
    print(json.dumps(state, default=str, sort_keys=False), flush=True)


if __name__ == "__main__":
    main()
