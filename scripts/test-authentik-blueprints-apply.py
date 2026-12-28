"""Apply the blueprint directory Authentik is given to a private fresh database: the packaged blueprints as the worker's
discovery instantiates them, then each custom one twice, with the models it touches unchanged by the second pass.
--dump-to also writes a pg_dump and the per-app access, brand flow and login stage decisions; --restore-from
pg_restores that dump into a fresh cluster, refuses migrations this release does not know, migrates, applies twice
and fails on any decision that differs."""

import argparse
from contextlib import redirect_stderr, redirect_stdout
import json
import os
import pathlib
import subprocess
import tempfile
import time
from urllib.parse import parse_qs, urlencode, urlsplit

EXPECTED_LOGIN = {
    "name": "default-authentication-login",
    "session_duration": "seconds=0",
    "remember_me_offset": "days=7",
    "remember_device": "days=30",
    "terminate_other_sessions": False,
    "network_binding": "no_binding",
    "geoip_binding": "no_binding",
}
EXPECTED_LOGIN_BINDINGS = [
    {
        "target__slug": "default-authentication-flow",
        "order": 100,
        "evaluate_on_plan": False,
        "re_evaluate_policies": True,
        "invalid_response_action": "retry",
        "policy_engine_mode": "any",
        "policy_bindings": 0,
    },
    {
        "target__slug": "initial-setup",
        "order": 100,
        "evaluate_on_plan": True,
        "re_evaluate_policies": False,
        "invalid_response_action": "retry",
        "policy_engine_mode": "any",
        "policy_bindings": 0,
    },
]
EXPECTED_CUSTOM = [
    "custom/domain-gate.yaml",
    "custom/embedded-outpost.yaml",
    "custom/grafana.yaml",
    "custom/login-persistence.yaml",
    "custom/user-settings-lock.yaml",
]
SEEDED_DROP = "artex-operator"
OWNER = "sammasak"
COORDINATOR = "claude-coordinator"
LOCKED = {
    "goauthentik.io/user/can-change-email": False,
    "goauthentik.io/user/can-change-username": False,
}
DENIED = dict.fromkeys(
    (
        "superuser",
        "grafana-viewer",
        "grafana-admin",
        "artex-operator",
        "home-owner",
        "friend",
        "stranger",
        "internal",
        "owner",
        "coordinator",
    ),
    False,
)
GRAFANA_ACCESS = DENIED | {
    "superuser": True,
    "grafana-viewer": True,
    "grafana-admin": True,
}
EXPECTED_ACCESS = {
    "grafana": GRAFANA_ACCESS,
    "sammasak-domain-gate": GRAFANA_ACCESS | {"artex-operator": True},
    "open-webui": DENIED | {"owner": True, "coordinator": True},
}
HOST = "auth.sammasak.dev"
OWNER_EMAIL = "owner@example.invalid"
GOOGLE_ID = "isolated-google-client-id"
GOOGLE_SECRET = "isolated-google-client-secret"
GOOGLE_CALLBACK = f"https://{HOST}/source/oauth/callback/google/"
GOOGLE_TOKEN = "https://oauth2.googleapis.com/token"
GOOGLE_PROFILE = "https://www.googleapis.com/oauth2/v1/userinfo"
GOOGLE_STATIC = {
    "https://accounts.google.com/.well-known/openid-configuration": {
        "issuer": "https://accounts.google.com",
        "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_endpoint": GOOGLE_TOKEN,
        "userinfo_endpoint": "https://openidconnect.googleapis.com/v1/userinfo",
        "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs",
        "code_challenge_methods_supported": ["plain", "S256"],
    },
    "https://www.googleapis.com/oauth2/v3/certs": {"keys": []},
}
GOOGLE_HTTP = {"profile": None, "calls": set()}
SEEDS_RESTORE = ("drop-membership", "future-migration")
SEEDS_APPLY = ("no-owner", "google-email-link", "google-admitted-group", "google-mfa-skip")


def emit(value):
    print(json.dumps(value, default=str, sort_keys=True), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=pathlib.Path)
    parser.add_argument("runtime", type=pathlib.Path)
    parser.add_argument("postgres_bin", type=pathlib.Path)
    parser.add_argument("blueprints", type=pathlib.Path)
    parser.add_argument("--dump-to", type=pathlib.Path)
    parser.add_argument("--restore-from", type=pathlib.Path)
    parser.add_argument(
        "--seed",
        choices=SEEDS_RESTORE + SEEDS_APPLY,
        default=None,
    )
    args = parser.parse_args()
    assert not (args.dump_to and args.restore_from)
    assert args.seed is None or (args.seed in SEEDS_APPLY) != bool(args.restore_from)
    package = args.package.resolve()
    runtime = args.runtime.resolve()
    pg = args.postgres_bin.resolve()
    blueprints = args.blueprints.absolute()
    assert runtime.is_relative_to(pathlib.Path(tempfile.gettempdir()).resolve())
    assert runtime.is_dir() and not any(runtime.iterdir())
    assert (blueprints / "custom").is_dir()
    outside = sorted(
        str(p.relative_to(blueprints))
        for p in blueprints.rglob("*")
        if not p.resolve().is_relative_to(blueprints.resolve())
    )
    if outside:
        emit({"outside": outside})
        raise SystemExit(1)
    runtime.chmod(0o700)
    os.environ.update(
        {
            "DJANGO_SETTINGS_MODULE": "authentik.root.settings",
            "AUTHENTIK_SECRET_KEY": "isolated-synthetic-fixture-only",
            "AUTHENTIK_POSTGRESQL__HOST": str(runtime / "socket"),
            "AUTHENTIK_POSTGRESQL__NAME": "fixture",
            "AUTHENTIK_POSTGRESQL__USER": "fixture",
            "AUTHENTIK_ERROR_REPORTING__ENABLED": "false",
            "AUTHENTIK_DISABLE_STARTUP_ANALYTICS": "true",
            "AUTHENTIK_DISABLE_UPDATE_CHECK": "true",
            "AUTHENTIK_EMAIL__HOST": "127.0.0.1",
            "AUTHENTIK_EMAIL__PORT": "9",
            "AUTHENTIK_BLUEPRINTS_DIR": str(blueprints),
            "GF_AUTH_GENERIC_OAUTH_CLIENT_ID": "isolated-client-id",
            "GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET": "isolated-client-secret",
            "OPEN_WEBUI_OAUTH_CLIENT_SECRET": "isolated-open-webui-secret",
            "GOOGLE_OAUTH_CLIENT_ID": GOOGLE_ID,
            "GOOGLE_OAUTH_CLIENT_SECRET": GOOGLE_SECRET,
        }
    )
    os.chdir(package)
    import authentik

    assert pathlib.Path(authentik.__file__).resolve().is_relative_to(package)
    import django

    django.setup()
    from django.conf import settings
    from authentik.lib.config import CONFIG

    db = settings.DATABASES["default"]
    assert db["HOST"] == str(runtime / "socket")
    assert db["NAME"] == "fixture" and db["USER"] == "fixture"
    assert CONFIG.get("blueprints_dir") == str(blueprints)
    assert not os.access("/run/postgresql", os.R_OK)
    assert not os.access("/run/secrets", os.R_OK)
    from django.core.management import call_command
    from django.db import connections
    from unittest import mock
    import requests

    mock.patch.object(requests.Session, "request", fake_http).start()

    data = runtime / "data"
    socket = runtime / "socket"
    socket.mkdir(mode=0o700)
    started = False
    with (runtime / "bootstrap.log").open("w") as log:
        try:
            subprocess.run(
                [
                    str(pg / "initdb"),
                    "-D",
                    str(data),
                    "--no-locale",
                    "--encoding=UTF8",
                    "--auth=trust",
                    "--username=fixture",
                ],
                stdout=log,
                stderr=log,
                check=True,
            )
            subprocess.run(
                [
                    str(pg / "pg_ctl"),
                    "-D",
                    str(data),
                    "-l",
                    str(runtime / "postgres.log"),
                    "-o",
                    f"-k {socket} -h '' -c shared_buffers=32MB -c max_connections=20",
                    "-w",
                    "start",
                ],
                stdout=log,
                stderr=log,
                check=True,
            )
            started = True
            subprocess.run(
                [str(pg / "createdb"), "-h", str(socket), "-U", "fixture", "fixture"],
                stdout=log,
                stderr=log,
                check=True,
            )
            if args.restore_from:
                subprocess.run(
                    [
                        str(pg / "pg_restore"),
                        "-h",
                        str(socket),
                        "-U",
                        "fixture",
                        "-d",
                        "fixture",
                        "--exit-on-error",
                        str(args.restore_from / "authentik.dump"),
                    ],
                    stdout=log,
                    stderr=log,
                    check=True,
                )
                emit({"restored": "authentik.dump"})
                refuse_downgrade(args.seed)
            import psycopg
            from lifecycle.system_migrations.install_id import (
                Migration as InstallIdMigration,
            )

            with psycopg.connect(
                host=str(socket), dbname="fixture", user="fixture", autocommit=True
            ) as bootstrap_connection:
                with bootstrap_connection.cursor() as cursor:
                    install_id = InstallIdMigration(cursor, bootstrap_connection)
                    if install_id.needs_migration():
                        install_id.run()
            settings.TEST = True
            with redirect_stdout(log), redirect_stderr(log):
                call_command(
                    "migrate_schemas", shared=True, interactive=False, verbosity=0
                )
            settings.TEST = False
            emit({"synthetic_migrations": "passed"})
            from dramatiq import get_broker
            from authentik.tenants.utils import get_current_tenant

            tenant = get_current_tenant()
            tenant.activate()
            broker = get_broker()
            broker.middleware = [
                m for m in broker.middleware if type(m).__name__ != "MetricsMiddleware"
            ]
            from authentik.root.signals import post_startup, pre_startup, startup

            sender = type("WorkerStartup", (object,), {})
            with redirect_stdout(log), redirect_stderr(log):
                pre_startup.send(sender=sender)
                startup.send(sender=sender)
                post_startup.send(sender=sender)
            if args.seed == "drop-membership":
                drop_membership()
            seed_users(args.seed)
            run(blueprints, restored=bool(args.restore_from), seed=args.seed)
            if args.dump_to:
                dump(args.dump_to, pg, socket, log)
            if args.restore_from:
                compare(args.restore_from)
                assert_state()
        except Exception as exc:
            log.flush()
            emit({"blueprints_apply": "error", "type": type(exc).__name__})
            print((runtime / "bootstrap.log").read_text()[-6000:], flush=True)
            raise
        finally:
            connections.close_all()
            if started:
                subprocess.run(
                    [
                        str(pg / "pg_ctl"),
                        "-D",
                        str(data),
                        "-m",
                        "immediate",
                        "-w",
                        "stop",
                    ],
                    stdout=log,
                    stderr=log,
                    check=True,
                )


def apply(instance):
    from authentik.blueprints.models import BlueprintInstanceStatus
    from authentik.blueprints.v1.importer import Importer
    from authentik.events.logs import capture_logs

    try:
        importer = Importer.from_string(instance.retrieve(), instance.context)
        valid, logs = importer.validate()
        if valid:
            with capture_logs() as logs:
                valid = importer.apply()
    except Exception as exc:
        valid, logs = False, [f"{type(exc).__name__}: {exc}"]
    instance.status = (
        BlueprintInstanceStatus.SUCCESSFUL if valid else BlueprintInstanceStatus.ERROR
    )
    instance.save()
    return valid, [
        log if isinstance(log, str) else {"event": log.event, **log.attributes}
        for log in logs
    ]


def snapshot():
    from django.forms.models import model_to_dict
    from authentik.core.models import Application, Group
    from authentik.outposts.models import Outpost
    from authentik.policies.models import PolicyBinding
    from authentik.providers.oauth2.models import OAuth2Provider
    from authentik.providers.proxy.models import ProxyProvider
    from authentik.sources.oauth.models import OAuthSource
    from authentik.stages.identification.models import IdentificationStage
    from authentik.stages.user_login.models import UserLoginStage
    from authentik.stages.user_write.models import UserWriteStage

    state = {}
    for model in (
        UserLoginStage,
        OAuth2Provider,
        ProxyProvider,
        Application,
        Outpost,
        Group,
        PolicyBinding,
        OAuthSource,
        IdentificationStage,
        UserWriteStage,
    ):
        rows = []
        for obj in model.objects.order_by("pk"):
            row = {}
            for key, value in model_to_dict(obj).items():
                if isinstance(value, list):
                    value = sorted(str(getattr(v, "pk", v)) for v in value)
                row[key] = value
            rows.append(row)
        state[model.__name__] = json.loads(json.dumps(rows, default=str))
    return state


def assert_open_webui():
    from django.test import Client, RequestFactory
    from django.urls import reverse
    from authentik.blueprints.models import BlueprintInstance
    from authentik.core.models import Application, Group, User
    from authentik.policies.views import PolicyAccessView
    from authentik.providers.oauth2.models import OAuth2Provider
    from authentik.providers.oauth2.views.jwks import JWKSView
    from authentik.providers.oauth2.views.provider import ProviderInfoView

    provider = OAuth2Provider.objects.get(name="open-webui")
    application = Application.objects.get(slug="open-webui")
    mappings = list(provider.property_mappings.all())
    request = RequestFactory().get("/", HTTP_HOST="auth.sammasak.dev", secure=True)
    info = ProviderInfoView()
    info.request = request
    discovery = info.get_info(provider)
    jwk = (
        JWKSView.get_jwk_for_key(provider.signing_key, "sig")
        if provider.signing_key
        else {}
    )
    observed = {
        "signing_key": getattr(provider.signing_key, "name", None),
        "id_token_alg": discovery["id_token_signing_alg_values_supported"],
        "jwk": [jwk.get("kty"), jwk.get("alg"), jwk.get("use"), bool(jwk.get("kid"))],
        "jwks_uri": discovery["jwks_uri"],
        "discovery_issuer": discovery["issuer"],
        "client_type": provider.client_type,
        "grant_types": provider.grant_types,
        "client_id": provider.client_id,
        "client_secret": provider.client_secret,
        "scopes": sorted(m.scopemapping.scope_name for m in mappings),
        "redirect_uris": [
            [str(u.matching_mode), u.url, str(u.redirect_uri_type)]
            for u in provider.redirect_uris
        ],
        "sub_mode": provider.sub_mode,
        "issuer": provider.get_issuer(request),
        "application_provider": application.provider_id == provider.pk,
        "discovery": reverse(
            "authentik_providers_oauth2:provider-info",
            kwargs={"application_slug": application.slug},
        ),
        "policy_engine_mode": application.policy_engine_mode,
    }
    bindings = [
        [b.group.name if b.group else None, b.user_id, b.policy_id, b.enabled, b.negate]
        for b in application.bindings.all()
    ]
    emit({"open_webui": observed, "open_webui_bindings": bindings})
    assert len(mappings) == 3 and None not in mappings, observed
    assert observed == {
        "signing_key": "authentik Self-signed Certificate",
        "id_token_alg": ["RS256"],
        "jwk": ["RSA", "RS256", "sig", True],
        "jwks_uri": "https://auth.sammasak.dev/application/o/open-webui/jwks/",
        "discovery_issuer": "https://auth.sammasak.dev/application/o/open-webui/",
        "client_type": "confidential",
        "grant_types": ["authorization_code"],
        "client_id": "open-webui",
        "client_secret": "isolated-open-webui-secret",
        "scopes": ["email", "openid", "profile"],
        "redirect_uris": [
            ["strict", "https://chat.sammasak.dev/oauth/oidc/callback", "authorization"]
        ],
        "sub_mode": "user_uuid",
        "issuer": "https://auth.sammasak.dev/application/o/open-webui/",
        "application_provider": True,
        "discovery": "/application/o/open-webui/.well-known/openid-configuration",
        "policy_engine_mode": "any",
    }, observed
    expect_owners("assistant_owners")
    owners = Group.objects.get(name="assistant-owners")
    superusers = Group.objects.create(name="isolated-superusers", is_superuser=True)
    users = {
        "owner": User.objects.get(username=OWNER),
        "coordinator": User.objects.get(username=COORDINATOR),
    }
    for name, group in (
        ("hand-added", owners),
        ("outsider", None),
        ("superuser", superusers),
    ):
        user = User.objects.create(username=f"isolated-{name}")
        if group:
            user.groups.add(group)
        users[name] = user
    assert users["superuser"].is_superuser and not users["outsider"].is_superuser
    assert not users["owner"].is_superuser and not users["coordinator"].is_superuser
    assert owners_members() == sorted([OWNER, COORDINATOR, "isolated-hand-added"])
    valid, logs = apply(BlueprintInstance.objects.get(path="custom/open-webui.yaml"))
    assert valid, logs
    expect_owners("assistant_owners_after_reapply")
    view = PolicyAccessView()
    view.request = request
    view.application = application
    access = {name: view.user_has_access(user).passing for name, user in users.items()}
    emit({"open_webui_access": access})
    if access != {
        "owner": True,
        "coordinator": True,
        "hand-added": False,
        "outsider": False,
        "superuser": False,
    }:
        emit({"open_webui_access_wrong": access})
        raise SystemExit(1)
    assert bindings == [["assistant-owners", None, None, True, False]], bindings
    from django.conf import settings

    settings.TEST = True
    client = Client()
    client.force_login(users["owner"])

    def authorize():
        response = client.get(
            "/application/o/authorize/",
            {
                "client_id": "open-webui",
                "response_type": "code",
                "redirect_uri": "https://chat.sammasak.dev/oauth/oidc/callback",
                "scope": "openid email profile",
                "state": "isolated-state",
            },
            secure=True,
            HTTP_HOST="auth.sammasak.dev",
        )
        location = urlsplit(response.get("Location", ""))
        query = parse_qs(location.query)
        return [response.status_code, location.path, query.get("error"), "code" in query]

    granted = authorize()
    OAuth2Provider.objects.filter(pk=provider.pk).update(grant_types=[])
    refused = authorize()
    OAuth2Provider.objects.filter(pk=provider.pk).update(
        grant_types=provider.grant_types
    )
    settings.TEST = False
    emit({"open_webui_authorize": granted, "open_webui_authorize_no_grant": refused})
    assert granted == [302, "/oauth/oidc/callback", None, True], granted
    assert refused == [302, "/oauth/oidc/callback", ["invalid_request"], False], refused


def assert_bindings():
    from django.test import RequestFactory
    from authentik.core.apps import AppAccessWithoutBindings
    from authentik.core.models import Application, Group, User, UserTypes
    from authentik.policies.models import PolicyBinding
    from authentik.policies.views import PolicyAccessView

    applications = list(Application.objects.order_by("slug"))
    unbound = [
        a.slug
        for a in applications
        if not PolicyBinding.objects.filter(target=a, enabled=True).exists()
    ]
    emit(
        {
            "default_app_access": AppAccessWithoutBindings.get(),
            "unbound_applications": unbound,
        }
    )
    if unbound:
        raise SystemExit(1)
    superusers, _ = Group.objects.get_or_create(
        name="isolated-superusers", defaults={"is_superuser": True}
    )
    personas = {
        "superuser": (superusers, UserTypes.INTERNAL),
        "grafana-viewer": (
            Group.objects.get(name="grafana-viewers"),
            UserTypes.INTERNAL,
        ),
        "grafana-admin": (Group.objects.get(name="grafana-admins"), UserTypes.INTERNAL),
        "artex-operator": (
            Group.objects.get(name="artex-operators"),
            UserTypes.INTERNAL,
        ),
        "home-owner": (
            Group.objects.get_or_create(name="home-owners")[0],
            UserTypes.INTERNAL,
        ),
        "friend": (
            Group.objects.get_or_create(name="home-friends")[0],
            UserTypes.EXTERNAL,
        ),
        "stranger": (None, UserTypes.EXTERNAL),
        "internal": (None, UserTypes.INTERNAL),
    }
    assert set(personas) | {"owner", "coordinator"} == set(DENIED), personas
    users = {
        "owner": User.objects.get(username=OWNER),
        "coordinator": User.objects.get(username=COORDINATOR),
    }
    for name, (group, kind) in personas.items():
        user = User.objects.create(username=f"isolated-persona-{name}", type=kind)
        if group:
            user.groups.add(group)
        users[name] = user
    assert users["superuser"].is_superuser
    assert not any(users[n].is_superuser for n in personas if n != "superuser")
    request = RequestFactory().get("/", HTTP_HOST="auth.sammasak.dev", secure=True)
    access = {}
    for application in applications:
        view = PolicyAccessView()
        view.request = request
        view.application = application
        access[application.slug] = {
            name: view.user_has_access(user).passing for name, user in users.items()
        }
    emit({"application_access": access})
    expected = {slug: EXPECTED_ACCESS.get(slug) for slug in access}
    if access != expected:
        emit({"application_access_wrong": access, "expected": expected})
        raise SystemExit(1)


def run(blueprints, restored=False, seed=None):
    from authentik.blueprints.models import BlueprintInstance, BlueprintInstanceStatus
    from authentik.blueprints.v1.labels import LABEL_AUTHENTIK_INSTANTIATE
    from authentik.blueprints.v1.tasks import blueprints_find

    emit(
        {
            "instances_at_startup": sorted(
                BlueprintInstance.objects.values_list("path", "status")
            )
        }
    )
    instances = []
    for found in sorted(blueprints_find(), key=lambda b: b.path):
        if (
            found.meta
            and found.meta.labels.get(LABEL_AUTHENTIK_INSTANTIATE, "").lower()
            == "false"
        ):
            continue
        instance = BlueprintInstance.objects.filter(path=found.path).first()
        if not instance:
            instance = BlueprintInstance.objects.create(
                name=found.meta.name if found.meta else found.path,
                path=found.path,
                context={},
                status=BlueprintInstanceStatus.UNKNOWN,
                enabled=True,
                managed_models=[],
                metadata={},
            )
        instances.append(instance)
    custom = [i for i in instances if i.path.startswith("custom/")]
    pending = [i for i in instances if i not in custom]
    expected_custom = sorted(
        str(p.relative_to(blueprints)) for p in (blueprints / "custom").rglob("*.yaml")
    )
    assert [i.path for i in custom] == expected_custom, [i.path for i in custom]
    assert set(EXPECTED_CUSTOM) <= set(expected_custom), expected_custom
    emit({"packaged": len(pending), "custom": [i.path for i in custom]})
    for attempt in range(1, 4):
        failures = {}
        for instance in pending:
            valid, logs = apply(instance)
            if not valid:
                failures[instance.path] = logs
        emit({"packaged_pass": attempt, "unapplied": sorted(failures)})
        pending = [i for i in pending if i.path in failures]
        if not pending:
            break
    if pending:
        for path, logs in sorted(failures.items()):
            emit({"invalid": path, "logs": logs})
        emit({"failed": sorted(failures)})
        raise SystemExit(1)
    states = []
    for attempt in (1, 2):
        failures = {}
        for instance in custom:
            valid, logs = apply(instance)
            if valid:
                emit({"custom_pass": attempt, "applied": instance.path})
            else:
                failures[instance.path] = logs
        if failures:
            for path, logs in sorted(failures.items()):
                emit({"invalid": path, "pass": attempt, "logs": logs})
            emit({"assistant_owners": owners_members()})
            emit({"failed": sorted(failures)})
            raise SystemExit(1)
        states.append(snapshot())
    changed = sorted(k for k in states[0] if states[0][k] != states[1][k])
    if changed:
        emit({"not_idempotent": changed, "first": states[0], "second": states[1]})
        raise SystemExit(1)
    emit({"idempotent": True, "custom_applied": len(custom)})
    if restored:
        return
    assert_state()
    if "custom/open-webui.yaml" in expected_custom:
        assert_open_webui()
    assert_bindings()
    if "custom/google.yaml" in expected_custom:
        assert_google(seed)
    else:
        assert_no_google()
    emit(
        {
            "custom_applied": len(custom),
            "custom_total": len(expected_custom),
            "idempotent": True,
            "rows": {k: len(v) for k, v in states[1].items()},
        }
    )


def refuse_downgrade(seed):
    from django.db import connections
    from django.db.migrations.loader import MigrationLoader

    connection = connections["default"]
    if seed == "future-migration":
        with connection.cursor() as cursor:
            cursor.execute(
                "INSERT INTO django_migrations (app, name, applied)"
                " VALUES ('authentik_core', '9999_from_a_newer_release', now())"
            )
    loader = MigrationLoader(connection, ignore_no_migrations=True)
    known = set(loader.disk_migrations) | {
        tuple(r) for m in loader.disk_migrations.values() for r in m.replaces
    }
    unknown = sorted(
        f"{app}.{name}"
        for app, name in loader.applied_migrations
        if app in loader.migrated_apps and (app, name) not in known
    )
    emit({"migrations_unknown_to_this_release": unknown})
    if unknown:
        emit({"downgrade_refused": unknown})
        raise SystemExit(1)


def seed_users(seed):
    from authentik.core.models import User, UserTypes

    names = [COORDINATOR] if seed == "no-owner" else [OWNER, COORDINATOR]
    for name in names:
        User.objects.get_or_create(username=name, defaults={"type": UserTypes.INTERNAL})
    emit({"seed_users": names})


def owners_members():
    from authentik.core.models import Group

    group = Group.objects.filter(name="assistant-owners").first()
    return group and sorted(group.users.values_list("username", flat=True))


def expect_owners(key):
    members = owners_members()
    emit({key: members})
    if members != [COORDINATOR, OWNER]:
        emit({"assistant_owners_wrong": members})
        raise SystemExit(1)


def drop_membership():
    from authentik.core.models import User

    user = User.objects.get(username=f"isolated-persona-{SEEDED_DROP}")
    groups = sorted(user.groups.values_list("name", flat=True))
    emit({"seed_dropped_membership": groups})
    user.groups.clear()


def decisions():
    from django.db.models import Count
    from django.test import RequestFactory
    from authentik.brands.models import Brand
    from authentik.core.apps import AppAccessWithoutBindings
    from authentik.core.models import Application, User
    from authentik.flows.models import FlowStageBinding
    from authentik.policies.views import PolicyAccessView
    from authentik.stages.user_login.models import UserLoginStage

    users = list(
        User.objects.filter(username__startswith="isolated-").order_by("username")
    )
    request = RequestFactory().get("/", HTTP_HOST="auth.sammasak.dev", secure=True)
    access = {}
    for application in Application.objects.order_by("slug"):
        view = PolicyAccessView()
        view.request = request
        view.application = application
        access[application.slug] = {
            u.username: view.user_has_access(u).passing for u in users
        }
    brand = Brand.objects.get(domain="authentik-default", default=True)
    flows = {
        field: getattr(getattr(brand, field), "slug", None)
        for field in (
            "flow_authentication",
            "flow_invalidation",
            "flow_recovery",
            "flow_unenrollment",
            "flow_user_settings",
            "flow_device_code",
        )
    }
    login_flow = flows["flow_authentication"]
    stages = list(
        FlowStageBinding.objects.filter(target__slug=login_flow)
        .annotate(policy_bindings=Count("bindings"))
        .order_by("order", "stage__name")
        .values(
            "stage__name",
            "order",
            "evaluate_on_plan",
            "re_evaluate_policies",
            "invalid_response_action",
            "policy_engine_mode",
            "policy_bindings",
        )
    )
    login = list(UserLoginStage.objects.order_by("name").values(*EXPECTED_LOGIN))
    return json.loads(
        json.dumps(
            {
                "default_app_access": AppAccessWithoutBindings.get(),
                "application_access": access,
                "brand_flows": flows,
                "login_flow_stages": stages,
                "login_stages": login,
            },
            default=str,
            sort_keys=True,
        )
    )


def dump(target, pg, socket, log):
    from authentik.core.models import Group, User

    owner, _ = User.objects.get_or_create(username="isolated-owner")
    owner.groups.add(
        Group.objects.get(name="grafana-admins"),
        Group.objects.get(name="isolated-superusers"),
    )
    before = decisions()
    for slug in ("grafana", "sammasak-domain-gate"):
        assert before["application_access"][slug]["isolated-owner"], before
    assert before["login_flow_stages"], before
    assert not any(
        d["isolated-persona-internal"] for d in before["application_access"].values()
    ), before
    target.mkdir(parents=True, exist_ok=True)
    (target / "decisions.json").write_text(json.dumps(before, sort_keys=True))
    subprocess.run(
        [
            str(pg / "pg_dump"),
            "-h",
            str(socket),
            "-U",
            "fixture",
            "-Fc",
            "-f",
            str(target / "authentik.dump"),
            "fixture",
        ],
        stdout=log,
        stderr=log,
        check=True,
    )
    emit(
        {
            "dumped": "authentik.dump",
            "users": len(next(iter(before["application_access"].values()))),
            "applications": sorted(before["application_access"]),
            "login_flow_stages": len(before["login_flow_stages"]),
        }
    )


def compare(source):
    before = json.loads((source / "decisions.json").read_text())
    after = decisions()
    differences = []
    slugs = set(before["application_access"]) | set(after["application_access"])
    for slug in sorted(slugs):
        was = before["application_access"].get(slug, {})
        now = after["application_access"].get(slug, {})
        for user in sorted(set(was) | set(now)):
            if was.get(user) != now.get(user):
                differences.append(["access", slug, user, was.get(user), now.get(user)])
    for key in sorted(set(before) - {"application_access"}):
        if before[key] != after.get(key):
            differences.append([key, before[key], after.get(key)])
    emit({"restore_differences": differences})
    if differences:
        raise SystemExit(1)
    emit({"restore_decisions_identical": True})


def assert_state():
    from django.db.models import Count
    from authentik.flows.models import FlowStageBinding
    from authentik.outposts.apps import MANAGED_OUTPOST
    from authentik.outposts.models import Outpost
    from authentik.providers.oauth2.models import OAuth2Provider
    from authentik.providers.proxy.models import ProxyProvider
    from authentik.stages.user_login.models import UserLoginStage

    grafana = OAuth2Provider.objects.get(name="grafana")
    mappings = list(grafana.property_mappings.all())
    scopes = sorted(m.scopemapping.scope_name for m in mappings)
    emit({"grafana_scopes": scopes})
    assert len(mappings) == 3 and None not in mappings, scopes
    assert scopes == ["email", "openid", "profile"], scopes
    assert grafana.client_id == "isolated-client-id"
    grants = {
        p.name: sorted(p.grant_types) for p in OAuth2Provider.objects.order_by("name")
    }
    emit({"oauth2_grant_types": grants})
    assert grants["grafana"] == ["authorization_code"], grants
    assert all("authorization_code" in g for g in grants.values()), grants
    gate = ProxyProvider.objects.get(name="sammasak-domain-gate")
    embedded = Outpost.objects.get(managed=MANAGED_OUTPOST)
    emit(
        {
            "embedded_outpost": embedded.name,
            "providers": sorted(p.name for p in embedded.providers.all()),
            "authentik_host": embedded.config.authentik_host,
        }
    )
    assert embedded.providers.filter(pk=gate.pk).exists()
    assert embedded.config.authentik_host == "https://auth.sammasak.dev/"
    assert Outpost.objects.filter(name=embedded.name).count() == 1
    login = UserLoginStage.objects.filter(name=EXPECTED_LOGIN["name"]).values(
        *EXPECTED_LOGIN
    )
    observed = login.get()
    emit({"default_authentication_login": observed})
    assert observed == EXPECTED_LOGIN, observed
    bindings = list(
        FlowStageBinding.objects.filter(stage__name=EXPECTED_LOGIN["name"])
        .annotate(policy_bindings=Count("bindings"))
        .order_by("target__slug")
        .values(*EXPECTED_LOGIN_BINDINGS[0])
    )
    emit({"default_authentication_login_bindings": bindings})
    assert bindings == EXPECTED_LOGIN_BINDINGS, bindings
    assert_user_settings_lock()


def assert_user_settings_lock():
    from authentik.blueprints.models import BlueprintInstance
    from authentik.brands.models import Brand
    from authentik.core.models import User
    from authentik.tenants.models import Tenant

    packaged = BlueprintInstance.objects.exclude(path__startswith="custom/")
    reapplied = {i.path: apply(i)[0] for i in packaged.order_by("path")}
    emit({"packaged_after_custom": sorted(p for p, ok in reapplied.items() if not ok)})
    assert reapplied and all(reapplied.values()), reapplied
    tenant = Tenant.objects.values(
        "default_user_change_name",
        "default_user_change_email",
        "default_user_change_username",
    )
    emit({"tenant_defaults": list(tenant)})
    Tenant.objects.update(
        default_user_change_email=True, default_user_change_username=True
    )
    user, _ = User.objects.get_or_create(
        username="isolated-settings",
        defaults={"name": "Isolated", "email": "isolated@example.invalid"},
    )
    changed = settings_changes(user)
    emit({"user_settings_changed": changed})
    if changed != {"name": True, "username": False, "email": False}:
        emit({"user_settings_wrong": changed})
        raise SystemExit(1)
    brand = Brand.objects.get(domain="authentik-default", default=True)
    observed = {k: brand.attributes.get(k) for k in LOCKED}
    emit({"user_settings_brand": observed})
    assert observed == LOCKED, observed


def settings_changes(user):
    from django.conf import settings
    from django.test import Client
    from django.urls import reverse

    settings.TEST = True
    client = Client()
    client.force_login(user)
    url = reverse(
        "authentik_api:flow-executor",
        kwargs={"flow_slug": "default-user-settings-flow"},
    )
    attempts = {
        "name": "Renamed",
        "username": f"{user.username}-renamed",
        "email": "renamed@example.invalid",
    }
    changed = {}
    for key, value in attempts.items():
        challenge = client.get(url).json()
        assert challenge["component"] == "ak-stage-prompt", challenge
        data = {f["field_key"]: f["initial_value"] for f in challenge["fields"]}
        data[key] = value
        response = client.post(
            url,
            json.dumps({"component": "ak-stage-prompt", **data}),
            content_type="application/json",
            follow=True,
        ).json()
        user.refresh_from_db()
        changed[key] = getattr(user, key) == value
        emit({"user_settings_attempt": key, "errors": response.get("response_errors")})
    settings.TEST = False
    return changed


def fake_http(session, method, url, *args, **kwargs):
    import requests

    method = method.upper()
    GOOGLE_HTTP["calls"].add(f"{method} {url}")
    if method == "GET" and url in GOOGLE_STATIC:
        body = GOOGLE_STATIC[url]
    elif method == "POST" and url == GOOGLE_TOKEN:
        data = kwargs.get("data") or {}
        sent = [data.get(k) for k in ("client_id", "client_secret", "redirect_uri")]
        assert sent == [GOOGLE_ID, GOOGLE_SECRET, GOOGLE_CALLBACK], sent
        body = {
            "access_token": "isolated-access-token",
            "token_type": "Bearer",
            "expires_in": 3600,
        }
    elif method == "GET" and url == GOOGLE_PROFILE and GOOGLE_HTTP["profile"]:
        headers = kwargs.get("headers") or {}
        assert headers.get("Authorization") == "Bearer isolated-access-token", headers
        body = GOOGLE_HTTP["profile"]
    else:
        raise requests.ConnectionError(f"no network in this test: {method} {url}")
    response = requests.Response()
    response.status_code = 200
    response.url = url
    response.encoding = "utf-8"
    response.headers["Content-Type"] = "application/json"
    response._content = json.dumps(body).encode()
    return response


def signed_in(client):
    response = client.get("/api/v3/core/users/me/", secure=True, HTTP_HOST=HOST)
    if response.status_code != 200:
        return None
    return response.json()["user"]["username"]


def execute(client, url, payload=None):
    if payload is None:
        response = client.get(url, secure=True, HTTP_HOST=HOST)
    else:
        response = client.post(
            url,
            json.dumps(payload),
            content_type="application/json",
            secure=True,
            HTTP_HOST=HOST,
        )
    for _ in range(10):
        if response.status_code != 302:
            return response.json()
        response = client.get(response["Location"], secure=True, HTTP_HOST=HOST)
    raise AssertionError(f"the flow executor kept redirecting: {url}")


def google_sign_in(client, profile):
    from django.urls import reverse

    GOOGLE_HTTP["profile"] = profile
    start = client.get("/source/oauth/login/google/", secure=True, HTTP_HOST=HOST)
    target = urlsplit(start.get("Location", ""))
    query = parse_qs(target.query)
    redirect = [
        start.status_code,
        f"{target.scheme}://{target.netloc}{target.path}",
        query.get("client_id"),
        query.get("redirect_uri"),
        query.get("scope"),
        query.get("response_type"),
    ]
    callback = client.get(
        "/source/oauth/callback/google/",
        {"code": "isolated-code", "state": query["state"][0]},
        secure=True,
        HTTP_HOST=HOST,
    )
    landed = urlsplit(callback.get("Location", ""))
    flow = None
    url = None
    components = []
    if landed.path.startswith("/if/flow/"):
        flow = landed.path.split("/")[3]
        url = reverse("authentik_api:flow-executor", kwargs={"flow_slug": flow})
        url = f"{url}?{urlencode({'query': landed.query})}"
        challenge = execute(client, url)
        components.append(challenge.get("component"))
    GOOGLE_HTTP["profile"] = None
    return {
        "redirect": redirect,
        "callback": [callback.status_code, landed.path, landed.fragment],
        "flow": flow,
        "url": url,
        "components": components,
        "user": signed_in(client),
    }


def app_access(user):
    from django.test import RequestFactory
    from authentik.core.models import Application
    from authentik.policies.views import PolicyAccessView

    request = RequestFactory().get("/", HTTP_HOST=HOST, secure=True)
    access = {}
    for application in Application.objects.order_by("slug"):
        view = PolicyAccessView()
        view.request = request
        view.application = application
        access[application.slug] = view.user_has_access(user).passing
    return access


def admitted_groups():
    from authentik.core.models import Application, Group
    from authentik.policies.models import PolicyBinding

    bound = PolicyBinding.objects.filter(
        enabled=True,
        target__in=list(Application.objects.values_list("pbm_uuid", flat=True)),
        group__isnull=False,
    )
    names = set(bound.values_list("group__name", flat=True))
    return names | set(Group.objects.filter(is_superuser=True).values_list("name", flat=True))


def owner_state():
    from authentik.core.models import User

    owner = User.objects.get(username=OWNER)
    row = {
        k: getattr(owner, k)
        for k in ("username", "email", "name", "is_active", "type", "path", "attributes")
    }
    return json.loads(
        json.dumps(
            {
                "row": row,
                "superuser": owner.is_superuser,
                "groups": sorted(owner.groups.values_list("name", flat=True)),
                "access": app_access(owner),
            },
            default=str,
            sort_keys=True,
        )
    )


def static_device(user, *tokens):
    from authentik.stages.authenticator_static.models import StaticDevice, StaticToken

    device = StaticDevice.objects.create(user=user, name="isolated-static", confirmed=True)
    for token in tokens:
        StaticToken.objects.create(device=device, token=token)


def password_sign_in(username="fixture-password", token=None):
    from django.test import Client
    from django.urls import reverse
    from authentik.core.models import User

    user = User.objects.create(username=username, email=f"{username}@example.invalid")
    user.set_password("fixture-password-only")
    user.save()
    answers = {
        "ak-stage-identification": {"uid_field": user.username},
        "ak-stage-password": {"password": "fixture-password-only"},
        "ak-stage-user-login": {"remember_me": False},
    }
    if token:
        static_device(user, token)
        answers["ak-stage-authenticator-validate"] = {"code": token}
    client = Client()
    url = reverse(
        "authentik_api:flow-executor", kwargs={"flow_slug": "default-authentication-flow"}
    )
    challenge = execute(client, url)
    sources = [[s["name"], s["challenge"].get("to")] for s in challenge.get("sources", [])]
    components = [challenge["component"]]
    while challenge["component"] in answers and len(components) < 6:
        component = challenge["component"]
        challenge = execute(client, url, {"component": component, **answers[component]})
        components.append(challenge["component"])
    return {"sources": sources, "components": components, "user": signed_in(client)}


def check(key, observed, expected):
    emit({key: observed})
    if observed != expected:
        emit({f"{key}_wrong": observed, "expected": expected})
        raise SystemExit(1)


def assert_no_google():
    from authentik.sources.oauth.models import OAuthSource
    from authentik.stages.identification.models import IdentificationStage

    stage = IdentificationStage.objects.get(name="default-authentication-identification")
    check(
        "google_absent",
        {
            "oauth_sources": sorted(OAuthSource.objects.values_list("slug", flat=True)),
            "identification_sources": sorted(s.slug for s in stage.sources.all()),
            "password_sign_in": password_sign_in(),
        },
        {
            "oauth_sources": [],
            "identification_sources": [],
            "password_sign_in": {
                "sources": [],
                "components": [
                    "ak-stage-identification",
                    "ak-stage-password",
                    "ak-stage-user-login",
                    "xak-flow-redirect",
                ],
                "user": "fixture-password",
            },
        },
    )


def flow_stages(slug):
    from authentik.flows.models import FlowStageBinding

    return [
        [b.order, b.stage.name, str(b.stage.pk)]
        for b in FlowStageBinding.objects.filter(target__slug=slug).order_by("order")
    ]


def assert_google(seed):
    from django.conf import settings
    from django.test import Client
    from authentik.blueprints.models import BlueprintInstance
    from authentik.core.models import Group, User
    from authentik.flows.models import Flow
    from authentik.sources.oauth.models import OAuthSource, UserOAuthSourceConnection
    from authentik.stages.identification.models import IdentificationStage
    from authentik.stages.user_write.models import UserWriteStage

    packaged = BlueprintInstance.objects.exclude(path__startswith="custom/")
    reapplied = {i.path: apply(i)[0] for i in packaged.order_by("path")}
    assert reapplied and all(reapplied.values()), reapplied
    mfa = [b for b in flow_stages("default-authentication-flow") if b[1].endswith("-mfa-validation")]
    source = OAuthSource.objects.get(slug="google")
    stage = IdentificationStage.objects.get(name="default-authentication-identification")
    write = UserWriteStage.objects.get(name="google-source-enrollment-write")
    check(
        "google_source",
        {
            "provider_type": source.provider_type,
            "enabled": source.enabled,
            "consumer_key": source.consumer_key,
            "consumer_secret": source.consumer_secret,
            "user_matching_mode": source.user_matching_mode,
            "group_matching_mode": source.group_matching_mode,
            "authentication_flow": source.authentication_flow.slug,
            "enrollment_flow": source.enrollment_flow.slug,
            "user_path": source.get_user_path(),
            "user_mappings": sorted(m.name for m in source.user_property_mappings.all()),
            "group_mappings": source.group_property_mappings.count(),
            "source_bindings": source.bindings.count(),
            "write_stage": [
                write.user_creation_mode,
                write.user_type,
                write.create_users_group_id,
                write.create_users_as_inactive,
            ],
            "identification_sources": sorted(s.slug for s in stage.sources.all()),
            "identification_user_fields": sorted(stage.user_fields),
            "authentication_stages": [
                [o, n, pk == mfa[0][2]] for o, n, pk in flow_stages(source.authentication_flow.slug)
            ],
            "password_mfa_stage": [m[1] for m in mfa],
        },
        {
            "provider_type": "google",
            "enabled": True,
            "consumer_key": GOOGLE_ID,
            "consumer_secret": GOOGLE_SECRET,
            "user_matching_mode": "identifier",
            "group_matching_mode": "identifier",
            "authentication_flow": "google-source-authentication",
            "enrollment_flow": "google-source-enrollment",
            "user_path": "goauthentik.io/sources/google",
            "user_mappings": ["google-username"],
            "group_mappings": 0,
            "source_bindings": 0,
            "write_stage": ["always_create", "external", None, False],
            "identification_sources": ["google"],
            "identification_user_fields": ["email", "username"],
            "authentication_stages": [
                [30, "default-authentication-mfa-validation", True],
                [100, "google-source-authentication-login", False],
            ],
            "password_mfa_stage": ["default-authentication-mfa-validation"],
        },
    )
    emit({"google_after_packaged_reapply": sorted(reapplied)})
    if seed == "google-email-link":
        OAuthSource.objects.filter(pk=source.pk).update(user_matching_mode="email_link")
        emit({"seed_user_matching_mode": "email_link"})
    if seed == "google-admitted-group":
        UserWriteStage.objects.filter(pk=write.pk).update(
            create_users_group=Group.objects.get(name="grafana-viewers")
        )
        emit({"seed_create_users_group": "grafana-viewers"})
    User.objects.filter(username=OWNER).update(email=OWNER_EMAIL)
    before = owner_state()
    settings.TEST = True
    check(
        "password_sign_in",
        password_sign_in(),
        {
            "sources": [["Google", "/source/oauth/login/google/"]],
            "components": [
                "ak-stage-identification",
                "ak-stage-password",
                "ak-stage-user-login",
                "xak-flow-redirect",
            ],
            "user": "fixture-password",
        },
    )

    def profile(n, **overrides):
        return {
            "id": f"10000000000000000000{n}",
            "email": f"visitor{n}@example.invalid",
            "verified_email": True,
            "name": f"Visitor {n}",
        } | overrides

    def connected(identifier):
        return sorted(
            UserOAuthSourceConnection.objects.filter(
                source=source, identifier=identifier
            ).values_list("user__username", flat=True)
        )

    visitor = profile(1)
    first = google_sign_in(Client(), visitor)
    check(
        "google_redirect",
        first["redirect"],
        [
            302,
            "https://accounts.google.com/o/oauth2/auth",
            [GOOGLE_ID],
            [GOOGLE_CALLBACK],
            ["email profile"],
            ["code"],
        ],
    )
    created = User.objects.get(username="google-100000000000000000001")
    groups = sorted(created.groups.values_list("name", flat=True))
    check(
        "google_new_user",
        {
            "signed_in_as": first["user"],
            "flow": first["flow"],
            "components": first["components"],
            "superuser": created.is_superuser,
            "type": str(created.type),
            "path": created.path,
            "email": created.email,
            "groups": groups,
            "admitted_groups": sorted(set(groups) & admitted_groups()),
            "access": sorted(slug for slug, ok in app_access(created).items() if ok),
            "connection": connected(visitor["id"]),
        },
        {
            "signed_in_as": created.username,
            "flow": "google-source-enrollment",
            "components": ["xak-flow-redirect"],
            "superuser": False,
            "type": "external",
            "path": "goauthentik.io/sources/google",
            "email": visitor["email"],
            "groups": [],
            "admitted_groups": [],
            "access": [],
            "connection": [created.username],
        },
    )
    check(
        "google_new_user_settings",
        settings_changes(created),
        {"name": True, "username": False, "email": False},
    )
    settings.TEST = True
    again = google_sign_in(Client(), visitor)
    check(
        "google_return",
        {
            "signed_in_as": again["user"],
            "flow": again["flow"],
            "google_users": User.objects.filter(username__startswith="google-").count(),
        },
        {
            "signed_in_as": created.username,
            "flow": "google-source-authentication",
            "google_users": 1,
        },
    )
    denied = {
        "unverified": profile(3, verified_email=False),
        "verified_missing": {k: v for k, v in profile(8).items() if k != "verified_email"},
        "verified_as_text": profile(4, verified_email="true"),
        "no_email": profile(5, email=""),
        "owner_email_other_case": profile(6, email=OWNER_EMAIL.upper()),
    }
    outcomes = {}
    for name, identity in denied.items():
        attempt = google_sign_in(Client(), identity)
        outcomes[name] = [
            attempt["user"],
            User.objects.filter(username=f"google-{identity['id']}").count(),
            connected(identity["id"]),
        ]
    check("google_denied", outcomes, dict.fromkeys(denied, [None, 0, []]))
    twin = profile(2, email=OWNER_EMAIL, name="Not the owner")
    attempt = google_sign_in(Client(), twin)
    check(
        "google_same_email",
        {
            "signed_in_as": attempt["user"],
            "users_created": User.objects.filter(username=f"google-{twin['id']}").count(),
            "owner_unchanged": owner_state() == before,
            "owner_connections": UserOAuthSourceConnection.objects.filter(
                user__username=OWNER
            ).count(),
            "twin_connections": connected(twin["id"]),
        },
        {
            "signed_in_as": None,
            "users_created": 0,
            "owner_unchanged": True,
            "owner_connections": 0,
            "twin_connections": [],
        },
    )
    owner_client = Client()
    owner_client.force_login(User.objects.get(username=OWNER))
    listed = owner_client.get(
        "/api/v3/sources/all/user_settings/", secure=True, HTTP_HOST=HOST
    ).json()
    link = google_sign_in(owner_client, twin)
    taken = google_sign_in(owner_client, visitor)
    returning = google_sign_in(Client(), twin)
    stranger = google_sign_in(Client(), profile(7, email=OWNER_EMAIL))
    check(
        "google_linked",
        {
            "user_settings": [
                [s["object_uid"], s["component"], s["configure_url"]] for s in listed
            ],
            "link_callback": link["callback"],
            "linked_to": connected(twin["id"]),
            "taken_identity": [taken["user"], connected(visitor["id"])],
            "returning_as": returning["user"],
            "returning_flow": returning["flow"],
            "returning_components": returning["components"],
            "other_identifier_as": stranger["user"],
            "other_identifier_connections": connected(profile(7)["id"]),
            "owner_unchanged": owner_state() == before,
        },
        {
            "user_settings": [
                ["google", "ak-user-settings-source-oauth", "/source/oauth/login/google/"]
            ],
            "link_callback": [302, "/if/user/", "/settings;page-sources"],
            "linked_to": [OWNER],
            "taken_identity": [OWNER, ["google-100000000000000000001"]],
            "returning_as": OWNER,
            "returning_flow": "google-source-authentication",
            "returning_components": ["xak-flow-redirect"],
            "other_identifier_as": None,
            "other_identifier_connections": [],
            "owner_unchanged": True,
        },
    )
    if seed == "google-mfa-skip":
        OAuthSource.objects.filter(pk=source.pk).update(
            authentication_flow=Flow.objects.get(slug="default-source-authentication")
        )
        emit({"seed_authentication_flow": "default-source-authentication"})
    static_device(User.objects.get(username=OWNER), "isolated-token-1")
    client = Client()
    challenged = google_sign_in(client, twin)
    prompted = challenged["components"] == ["ak-stage-authenticator-validate"]
    answer = {"component": "ak-stage-authenticator-validate"}
    wrong = execute(client, challenged["url"], answer | {"code": "wrong-token"}) if prompted else {}
    after_wrong = signed_in(client)
    time.sleep(3)
    right = execute(client, challenged["url"], answer | {"code": "isolated-token-1"}) if prompted else {}
    check(
        "google_mfa",
        {
            "flow": challenged["flow"],
            "challenge": challenged["components"],
            "signed_in_before_code": challenged["user"],
            "after_wrong_code": [wrong.get("component"), after_wrong],
            "after_code": [right.get("component"), signed_in(client)],
            "password_path_with_device": password_sign_in("fixture-mfa", "isolated-token-2"),
            "owner_unchanged": owner_state() == before,
        },
        {
            "flow": "google-source-authentication",
            "challenge": ["ak-stage-authenticator-validate"],
            "signed_in_before_code": None,
            "after_wrong_code": ["ak-stage-authenticator-validate", None],
            "after_code": ["xak-flow-redirect", OWNER],
            "password_path_with_device": {
                "sources": [["Google", "/source/oauth/login/google/"]],
                "components": [
                    "ak-stage-identification",
                    "ak-stage-password",
                    "ak-stage-authenticator-validate",
                    "ak-stage-user-login",
                    "xak-flow-redirect",
                ],
                "user": "fixture-mfa",
            },
            "owner_unchanged": True,
        },
    )
    settings.TEST = False
    hosts = {"accounts.google.com", "oauth2.googleapis.com", "www.googleapis.com"}
    google = [c for c in GOOGLE_HTTP["calls"] if urlsplit(c.split()[1]).netloc in hosts]
    others = {urlsplit(c.split()[1]).netloc for c in GOOGLE_HTTP["calls"]} - hosts
    emit({"network_refused_hosts": sorted(others)})
    check(
        "google_network",
        sorted(google),
        sorted(
            [f"GET {u}" for u in GOOGLE_STATIC] + [f"POST {GOOGLE_TOKEN}", f"GET {GOOGLE_PROFILE}"]
        ),
    )


if __name__ == "__main__":
    main()
