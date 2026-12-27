import hmac
import json
import logging
import os
import sys
from contextlib import redirect_stdout
from typing import Any
from uuid import UUID

GRAFANA = "grafana"
DOMAIN_GATE = "sammasak-domain-gate"
FALLBACK_FLOW = "default-authentication-flow"
OUTPOST_CONFIG = (
    "authentik_host",
    "authentik_host_insecure",
    "authentik_host_browser",
    "log_level",
    "refresh_interval",
)


def matches_env(live: str, name: str) -> bool | None:
    configured = os.environ.get(name)
    if configured is None:
        return None
    return hmac.compare_digest(live.encode(), configured.encode())


def outpost() -> dict[str, Any] | None:
    from authentik.outposts.apps import MANAGED_OUTPOST
    from authentik.outposts.models import Outpost

    row = Outpost.objects.filter(managed=MANAGED_OUTPOST).first()
    if row is None:
        return None
    return {
        "name": row.name,
        "type": row.type,
        "managed": row.managed,
        "providers": sorted(p.name for p in row.providers.all()),
        "config_fields": sorted(row._config),
        "authentik_host": row._config.get("authentik_host"),
        "config": {k: row._config.get(k) for k in OUTPOST_CONFIG},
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
        "client_id_matches_configured": matches_env(
            grafana.client_id, "GF_AUTH_GENERIC_OAUTH_CLIENT_ID"
        ),
        "client_secret_matches_configured": matches_env(
            grafana.client_secret, "GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET"
        ),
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


def proxy_providers() -> list[dict[str, Any]]:
    from authentik.providers.proxy.models import ProxyProvider

    rows = []
    for p in ProxyProvider.objects.order_by("name"):
        raw = p.skip_path_regex
        lines = raw.split("\n") if raw != "" else []
        rows.append(
            {
                "name": p.name,
                "mode": p.mode,
                "skip_path_regex": lines,
                "unauthenticated_paths_empty": raw == "",
                "unauthenticated_paths_has_empty_line": "" in lines,
                "intercept_header_auth": p.intercept_header_auth,
                "basic_auth_enabled": p.basic_auth_enabled,
            }
        )
    return sorted(rows, key=lambda r: r["name"] != DOMAIN_GATE)


def bound_policies(target: UUID) -> list[dict[str, Any]]:
    from authentik.policies.models import Policy, PolicyBinding

    rows = []
    for pb in PolicyBinding.objects.filter(target_id=target).order_by("order"):
        policy = Policy.objects.get_subclass(pk=pb.policy_id) if pb.policy_id else None
        if policy is not None:
            kind = type(policy).__name__
        elif pb.group_id:
            kind = "group"
        else:
            kind = "user"
        rows.append(
            {
                "policy": policy.name if policy is not None else None,
                "policy_type": kind,
                "order": pb.order,
                "enabled": pb.enabled,
                "negate": pb.negate,
                "failure_result": pb.failure_result,
                "timeout": pb.timeout,
            }
        )
    return rows


def authentication_flow() -> dict[str, Any]:
    from authentik.brands.models import Brand
    from authentik.flows.models import Flow, FlowStageBinding, Stage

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
                "re_evaluate_policies": b.re_evaluate_policies,
                "evaluate_on_plan": b.evaluate_on_plan,
                "policies": bound_policies(b.pbm_uuid),
            }
        )
    return {
        "brand_domain": brand.domain if brand is not None else None,
        "brand_flow": flow.slug if flow is not None else None,
        "slug": slug,
        "authentication": Flow.objects.filter(slug=slug)
        .values_list("authentication", flat=True)
        .first(),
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
        "credential_check": [
            {
                "name": s.name,
                "backends": s.backends,
                "configure_flow": s.configure_flow.slug if s.configure_flow else None,
            }
            for s in PasswordStage.objects.order_by("name").select_related(
                "configure_flow"
            )
        ],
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


def applications() -> dict[str, Any]:
    from django.contrib.messages.storage.cookie import CookieStorage
    from django.test import RequestFactory

    from authentik.core.apps import AppAccessWithoutBindings
    from authentik.core.models import Application, User
    from authentik.policies.models import Policy, PolicyBinding
    from authentik.policies.types import PolicyRequest
    from authentik.policies.views import PolicyAccessView

    def binding_target(pb: PolicyBinding) -> dict[str, Any]:
        if pb.policy_id:
            policy = Policy.objects.get_subclass(pk=pb.policy_id)
            return {
                "target": "policy",
                "name": policy.name,
                "policy_type": type(policy).__name__,
            }
        if pb.group_id:
            return {"target": "group", "name": pb.group.name}
        return {"target": "user", "name": pb.user.username}

    class ReadOnlyAccess(PolicyAccessView):
        def modify_policy_request(self, request: PolicyRequest) -> PolicyRequest:
            request.debug = True
            return request

    http = RequestFactory().get("/", secure=True)
    http._messages = CookieStorage(http)
    view = ReadOnlyAccess()
    view.request = http

    def access(user: User) -> dict[str, Any]:
        result = view.user_has_access(user)
        return {
            "username": user.username,
            "is_superuser": user.is_superuser,
            "type": user.type,
            "allowed": result.passing,
            "messages": len(result.messages),
        }

    users = list(User.objects.filter(is_active=True).order_by("username"))
    rows = []
    unbound = []
    for app in Application.objects.order_by("slug"):
        bindings = []
        for pb in (
            PolicyBinding.objects.filter(target=app.pk)
            .select_related("group", "user")
            .order_by("order")
        ):
            bindings.append(
                {
                    "order": pb.order,
                    "enabled": pb.enabled,
                    "negate": pb.negate,
                    **binding_target(pb),
                }
            )
        if not any(b["enabled"] for b in bindings):
            unbound.append(app.slug)
        view.application = app
        logging.disable(logging.CRITICAL)
        try:
            rows_access = [access(u) for u in users]
        finally:
            logging.disable(logging.NOTSET)
        rows.append(
            {
                "slug": app.slug,
                "policy_engine_mode": app.policy_engine_mode,
                "bindings": bindings,
                "access": rows_access,
            }
        )
    return {
        "default_app_access": AppAccessWithoutBindings.get(),
        "applications": rows,
        "unbound_applications": unbound,
        "evaluations_with_messages": sorted(
            [r["slug"], a["username"]]
            for r in rows
            for a in r["access"]
            if a["messages"]
        ),
    }


def groups() -> list[dict[str, Any]]:
    from authentik.core.models import Group

    return [
        {
            "name": g.name,
            "is_superuser": g.is_superuser,
            "parents": sorted(p.name for p in g.parents.all()),
            "members": sorted(u.username for u in g.users.all()),
        }
        for g in Group.objects.order_by("name").prefetch_related("parents", "users")
    ]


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
        "proxy_providers": proxy_providers(),
        "authentication_flow": authentication_flow(),
        "stages": stages(),
        **applications(),
        "groups": groups(),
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
