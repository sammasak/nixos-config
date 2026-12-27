"""Run the Authentik state reader against a private seeded database: no secret reaches its output, and it cannot write."""

import argparse
import json
import os
import pathlib
import re
import subprocess
import sys
import tempfile
from contextlib import redirect_stderr, redirect_stdout

CLIENT_ID = "canary-grafana-client-id-7d1f0c"
CLIENT_SECRET = "canary-grafana-client-secret-91ab33"
GATE_CLIENT_ID = "canary-gate-client-id-4e02aa"
GATE_CLIENT_SECRET = "canary-gate-client-secret-b8c7d1"
COOKIE_SECRET = "canary-gate-cookie-secret-0f9e8d"
TOKEN = "canary-api-token-key-6a5b4c"
PASSWORD = "canary-akadmin-password-3c2b1a"
EXPRESSION = "return 'canary-policy-expression-5e4d3c' != ''"
OUTPOST_TOKEN = "canary-outpost-token-key-2b1a0f"
APP_EXPRESSION = (
    "return request.user.is_superuser or 'canary-app-expression-8d7c6b' == ''"
)
EMAIL = "canary-friend-email-4f3e2d@example.invalid"
SENTINEL = "canary-"
FREE_TEXT = {
    "user_name": "canary-friend-name-1a2b3c",
    "user_attributes": "canary-friend-attribute-4d5e6f",
    "user_path": "canary-friend-path-7a8b9c",
    "group_attributes": "canary-group-attribute-0d1e2f",
    "app_name": "canary-app-name-3a4b5c",
    "app_group": "canary-app-group-6d7e8f",
    "app_description": "canary-app-description-9a0b1c",
    "app_publisher": "canary-app-publisher-2d3e4f",
    "app_launch_url": "https://canary-app-launch-5a6b7c.example/",
    "raise_message": "canary-raise-message-1f2e3d",
    "none_expression": "canary-none-expression-4c5b6a",
    "gate_basic_user_attribute": "canary-gate-basic-user-attr-5e6f7a",
    "gate_basic_password_attribute": "canary-gate-basic-password-attr-8b9c0d",
    "skip_basic_user_attribute": "canary-skip-basic-user-attr-1e2f3a",
    "skip_basic_password_attribute": "canary-skip-basic-password-attr-4b5c6d",
    "skip_internal_host": "https://canary-skip-internal-host-7e8f9a.example",
}
SKIP_PATHS = "^/public/.*\n^/healthz$"
FORBIDDEN = re.compile(r"secret|key|token|password|client_id", re.IGNORECASE)
ALLOWED = {
    "client_id_matches_configured",
    "client_secret_matches_configured",
    "access_token_validity",
    "refresh_token_validity",
    "has_usable_password",
    "passwordless_flow",
}
TOP = {
    "read",
    "read_only_session",
    "embedded_outpost",
    "blueprints",
    "grafana",
    "domain_gate",
    "proxy_providers",
    "authentication_flow",
    "stages",
    "default_app_access",
    "applications",
    "unbound_applications",
    "evaluations_with_messages",
    "groups",
    "setup",
    "akadmin",
    "counts",
}
WRITE_PROBE = (
    "import os, django\n"
    "os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'authentik.root.settings')\n"
    "django.setup()\n"
    "from authentik.core.models import Group\n"
    "Group.objects.create(name='write-probe')\n"
)


def keys(value, path=""):
    if isinstance(value, dict):
        for k, v in value.items():
            yield f"{path}.{k}", k
            yield from keys(v, f"{path}.{k}")
    elif isinstance(value, list):
        for i, v in enumerate(value):
            yield from keys(v, f"{path}[{i}]")


def fail(**problem):
    print(json.dumps(problem), flush=True)
    sys.exit(1)


def seed():
    from authentik.blueprints.models import BlueprintInstance
    from authentik.brands.models import Brand
    from authentik.core.models import Application, Group, Token, User
    from authentik.crypto.builder import CertificateBuilder
    from authentik.flows.models import Flow, FlowStageBinding
    from authentik.outposts.apps import MANAGED_OUTPOST
    from authentik.outposts.models import Outpost
    from authentik.policies.expression.models import ExpressionPolicy
    from authentik.policies.models import PolicyBinding
    from authentik.providers.oauth2.models import OAuth2Provider, ScopeMapping
    from authentik.providers.proxy.models import ProxyProvider
    from authentik.stages.authenticator_validate.models import (
        AuthenticatorValidateStage,
    )
    from authentik.stages.identification.models import IdentificationStage
    from authentik.stages.password.models import PasswordStage
    from authentik.stages.user_login.models import UserLoginStage

    def flow(slug, designation):
        return Flow.objects.create(
            name=slug, slug=slug, title=slug, designation=designation
        )

    auth = flow("seed-authentication", "authentication")
    authz = flow("seed-authorization", "authorization")
    inval = flow("seed-invalidation", "invalidation")
    passwordless = flow("seed-passwordless", "authentication")
    builder = CertificateBuilder("seed-signing")
    builder.build(validity_days=1)
    signing = builder.save()
    mapping = ScopeMapping.objects.create(
        name="seed-openid", scope_name="openid", expression="return {}"
    )
    grafana = OAuth2Provider.objects.create(
        name="grafana",
        authorization_flow=authz,
        invalidation_flow=inval,
        client_type="confidential",
        client_id=CLIENT_ID,
        client_secret=CLIENT_SECRET,
        signing_key=signing,
        sub_mode="user_email",
        _redirect_uris=[
            {
                "matching_mode": "strict",
                "url": "https://grafana.example/login/generic_oauth",
                "redirect_uri_type": "authorization",
            }
        ],
    )
    grafana.property_mappings.add(mapping)
    gate = ProxyProvider.objects.create(
        name="sammasak-domain-gate",
        authorization_flow=authz,
        invalidation_flow=inval,
        external_host="https://auth.example",
        mode="forward_domain",
        cookie_domain="example",
        client_id=GATE_CLIENT_ID,
        client_secret=GATE_CLIENT_SECRET,
        cookie_secret=COOKIE_SECRET,
        access_token_validity="hours=24",
        refresh_token_validity="days=30",
        basic_auth_user_attribute=FREE_TEXT["gate_basic_user_attribute"],
        basic_auth_password_attribute=FREE_TEXT["gate_basic_password_attribute"],
    )
    for name, value in (
        ("seed-skip-blank", "\n"),
        ("seed-skip-trailing", "^/a\n"),
        ("seed-skip-middle", "^/a\n\n^/b"),
    ):
        ProxyProvider.objects.create(
            name=name,
            authorization_flow=authz,
            invalidation_flow=inval,
            external_host=f"https://{name}.example",
            mode="proxy",
            skip_path_regex=value,
        )
    ProxyProvider.objects.create(
        name="seed-skip",
        authorization_flow=authz,
        invalidation_flow=inval,
        external_host="https://skip.example",
        internal_host=FREE_TEXT["skip_internal_host"],
        mode="proxy",
        skip_path_regex=SKIP_PATHS,
        intercept_header_auth=False,
        basic_auth_enabled=True,
        basic_auth_user_attribute=FREE_TEXT["skip_basic_user_attribute"],
        basic_auth_password_attribute=FREE_TEXT["skip_basic_password_attribute"],
    )
    outpost, _ = Outpost.objects.update_or_create(
        managed=MANAGED_OUTPOST,
        defaults={
            "name": "authentik Embedded Outpost",
            "type": "proxy",
            "_config": {
                "authentik_host": "https://auth.example/",
                "authentik_host_insecure": False,
                "authentik_host_browser": "",
                "log_level": "info",
                "refresh_interval": "minutes=5",
                "kubernetes_namespace": "seed-unlisted",
            },
        },
    )
    outpost.providers.set([gate])
    outpost_token = outpost.token
    outpost_token.key = OUTPOST_TOKEN
    outpost_token.save()
    stages = [
        IdentificationStage.objects.create(
            name="seed-identification",
            user_fields=["username"],
            passwordless_flow=passwordless,
        ),
        PasswordStage.objects.create(
            name="seed-password",
            backends=["authentik.core.auth.InbuiltBackend"],
            configure_flow=flow("seed-password-change", "stage_configuration"),
        ),
        AuthenticatorValidateStage.objects.create(
            name="seed-mfa",
            not_configured_action="skip",
            device_classes=["totp", "webauthn"],
        ),
        UserLoginStage.objects.create(
            name="default-authentication-login", session_duration="hours=12"
        ),
    ]
    bindings = [
        FlowStageBinding.objects.create(
            target=auth, stage=stage, order=order, re_evaluate_policies=order == 20
        )
        for order, stage in zip((10, 20, 30, 100), stages, strict=True)
    ]
    PolicyBinding.objects.create(
        target=bindings[1],
        policy=ExpressionPolicy.objects.create(
            name="seed-password-optional", expression=EXPRESSION
        ),
        order=10,
        negate=True,
        failure_result=True,
        timeout=15,
    )
    Flow.objects.filter(pk=auth.pk).update(authentication="require_unauthenticated")
    Brand.objects.filter(default=True).update(default=False)
    Brand.objects.create(domain="seed.example", default=True, flow_authentication=auth)
    BlueprintInstance.objects.create(
        name="seed-grafana", path="custom/grafana.yaml", enabled=False, status="error"
    )
    admin = User.objects.create(username="akadmin", name="akadmin")
    admin.set_password(PASSWORD)
    admin.save()
    Token.objects.create(
        identifier="seed-canary", key=TOKEN, user=admin, intent="api", expiring=False
    )
    Group.objects.create(name="seed-group")
    root = Group.objects.create(name="seed-root", is_superuser=True)
    admins = Group.objects.create(name="seed-admins")
    admins.parents.add(root)
    viewers = Group.objects.create(
        name="seed-viewers", attributes={"note": FREE_TEXT["group_attributes"]}
    )
    people = {}
    for name, kind, group, active in (
        ("seed-owner", "internal", admins, True),
        ("seed-viewer", "internal", viewers, True),
        ("seed-friend", "external", None, True),
        ("seed-gone", "internal", viewers, False),
    ):
        person = User.objects.create(
            username=name,
            name=name,
            type=kind,
            is_active=active,
            email=EMAIL if name == "seed-friend" else "",
        )
        if name == "seed-friend":
            person.name = FREE_TEXT["user_name"]
            person.attributes = {"note": FREE_TEXT["user_attributes"]}
            person.path = FREE_TEXT["user_path"]
            person.save()
        if group:
            person.groups.add(group)
        people[name] = person
    superusers = ExpressionPolicy.objects.create(
        name="seed-superusers", expression=APP_EXPRESSION
    )
    grafana_app = Application.objects.create(
        name="grafana", slug="grafana", provider=grafana
    )
    PolicyBinding.objects.create(target=grafana_app, group=viewers, order=0)
    PolicyBinding.objects.create(target=grafana_app, policy=superusers, order=10)
    gate_app = Application.objects.create(
        name="gate", slug="sammasak-domain-gate", provider=gate
    )
    PolicyBinding.objects.create(
        target=gate_app, user=people["seed-friend"], order=0, negate=True
    )
    PolicyBinding.objects.create(target=gate_app, group=viewers, order=5, enabled=False)
    Application.objects.create(
        name=FREE_TEXT["app_name"],
        slug="seed-open",
        group=FREE_TEXT["app_group"],
        meta_description=FREE_TEXT["app_description"],
        meta_publisher=FREE_TEXT["app_publisher"],
        meta_launch_url=FREE_TEXT["app_launch_url"],
    )
    broken = Application.objects.create(name="broken", slug="seed-broken")
    PolicyBinding.objects.create(
        target=broken,
        policy=ExpressionPolicy.objects.create(
            name="seed-raises",
            expression=f"raise ValueError('{FREE_TEXT['raise_message']}')",
        ),
        order=0,
    )
    PolicyBinding.objects.create(
        target=broken,
        policy=ExpressionPolicy.objects.create(
            name="seed-returns-none",
            expression=f"x = '{FREE_TEXT['none_expression']}'\nreturn None",
        ),
        order=10,
    )
    secrets = {
        "grafana_client_id": CLIENT_ID,
        "grafana_client_secret": CLIENT_SECRET,
        "gate_client_id": GATE_CLIENT_ID,
        "gate_client_secret": GATE_CLIENT_SECRET,
        "gate_cookie_secret": COOKIE_SECRET,
        "token": TOKEN,
        "password": PASSWORD,
        "password_hash": User.objects.get(pk=admin.pk).password,
        "signing_key": signing.key_data,
        "policy_expression": "canary-policy-expression-5e4d3c",
        "outpost_token": OUTPOST_TOKEN,
        "app_expression": "canary-app-expression-8d7c6b",
        "user_email": EMAIL,
        **FREE_TEXT,
    }
    for i, value in enumerate(Token.objects.values_list("key", flat=True)):
        secrets[f"token_{i}"] = value
    for i, value in enumerate(
        OAuth2Provider.objects.values_list("client_secret", flat=True)
    ):
        secrets[f"oauth2_client_secret_{i}"] = value
    for i, value in enumerate(
        User.objects.exclude(password="").values_list("password", flat=True)
    ):
        secrets[f"user_password_{i}"] = value
    return secrets


def run(python, args, cwd, env):
    return subprocess.run(
        [python, "-I", *args],
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def check(reader, package, env, secrets, client_id, client_secret):
    result = run(
        sys.executable,
        [str(reader)],
        package,
        env
        | {
            "GF_AUTH_GENERIC_OAUTH_CLIENT_ID": client_id,
            "GF_AUTH_GENERIC_OAUTH_CLIENT_SECRET": client_secret,
        },
    )
    seen = result.stdout + result.stderr
    for name, value in secrets.items():
        if value and value in seen:
            fail(leak=name)
    if SENTINEL in seen:
        fail(leak="unnamed_sentinel")
    if result.returncode != 0:
        fail(
            reader="failed", returncode=result.returncode, stderr=result.stderr[-4000:]
        )
    lines = result.stdout.strip().splitlines()
    if len(lines) != 1:
        fail(reader="not one line", lines=len(lines))
    state = json.loads(lines[0])
    for path, name in keys(state):
        if name not in ALLOWED and FORBIDDEN.search(name):
            fail(forbidden_key=path)
    if set(state) != TOP:
        fail(top_level=sorted(set(state) ^ TOP))
    return state


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=pathlib.Path)
    parser.add_argument("reader", type=pathlib.Path)
    parser.add_argument("runtime", type=pathlib.Path)
    parser.add_argument("postgres_bin", type=pathlib.Path)
    parser.add_argument("pgoptions")
    args = parser.parse_args()
    package = args.package.resolve()
    runtime = args.runtime.resolve()
    pg = args.postgres_bin.resolve()
    assert runtime.is_relative_to(pathlib.Path(tempfile.gettempdir()).resolve())
    assert runtime.is_dir() and not any(runtime.iterdir())
    assert "default_transaction_read_only=on" in args.pgoptions
    runtime.chmod(0o700)
    socket = runtime / "socket"
    os.environ.update(
        {
            "DJANGO_SETTINGS_MODULE": "authentik.root.settings",
            "AUTHENTIK_SECRET_KEY": "isolated-synthetic-fixture-only",
            "AUTHENTIK_POSTGRESQL__HOST": str(socket),
            "AUTHENTIK_POSTGRESQL__NAME": "fixture",
            "AUTHENTIK_POSTGRESQL__USER": "fixture",
            "AUTHENTIK_ERROR_REPORTING__ENABLED": "false",
            "AUTHENTIK_DISABLE_STARTUP_ANALYTICS": "true",
            "AUTHENTIK_DISABLE_UPDATE_CHECK": "true",
        }
    )
    os.environ.pop("PGOPTIONS", None)
    base_env = dict(os.environ)
    os.chdir(package)
    import authentik

    assert pathlib.Path(authentik.__file__).resolve().is_relative_to(package)
    import django

    django.setup()
    from django.conf import settings
    from django.core.management import call_command
    from django.db import connections

    db = settings.DATABASES["default"]
    assert db["HOST"] == str(socket)
    assert not os.access("/run/postgresql", os.R_OK)
    assert not os.access("/run/secrets", os.R_OK)
    data = runtime / "data"
    socket.mkdir(mode=0o700)
    started = False
    with (runtime / "bootstrap.log").open("w") as log:
        try:
            for cmd in (
                [
                    str(pg / "initdb"),
                    "-D",
                    str(data),
                    "--no-locale",
                    "--encoding=UTF8",
                    "--auth=trust",
                    "--username=fixture",
                ],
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
            ):
                subprocess.run(cmd, stdout=log, stderr=log, check=True)
            started = True
            subprocess.run(
                [str(pg / "createdb"), "-h", str(socket), "-U", "fixture", "fixture"],
                stdout=log,
                stderr=log,
                check=True,
            )
            import psycopg
            from lifecycle.system_migrations.install_id import (
                Migration as InstallIdMigration,
            )

            with (
                psycopg.connect(
                    host=str(socket), dbname="fixture", user="fixture", autocommit=True
                ) as boot,
                boot.cursor() as cursor,
            ):
                InstallIdMigration(cursor, boot).run()
            settings.TEST = True
            with redirect_stdout(log), redirect_stderr(log):
                call_command(
                    "migrate_schemas", shared=True, interactive=False, verbosity=0
                )
            settings.TEST = False
            secrets = seed()
            connections.close_all()
            print(json.dumps({"seeded": sorted(secrets)}), flush=True)
            env = base_env | {"PGOPTIONS": args.pgoptions}
            state = check(args.reader, package, env, secrets, CLIENT_ID, CLIENT_SECRET)
            assert state["grafana"]["client_secret_matches_configured"] is True
            assert state["embedded_outpost"]["type"] == "proxy"
            assert state["embedded_outpost"]["config"] == {
                "authentik_host": "https://auth.example/",
                "authentik_host_insecure": False,
                "authentik_host_browser": "",
                "log_level": "info",
                "refresh_interval": "minutes=5",
            }
            flow_state = state["authentication_flow"]
            assert flow_state["authentication"] == "require_unauthenticated"
            password_binding = flow_state["bindings"][1]
            assert password_binding["re_evaluate_policies"] is True
            assert flow_state["bindings"][0]["re_evaluate_policies"] is False
            assert isinstance(password_binding["evaluate_on_plan"], bool)
            assert password_binding["policies"] == [
                {
                    "policy": "seed-password-optional",
                    "policy_type": "ExpressionPolicy",
                    "order": 10,
                    "enabled": True,
                    "negate": True,
                    "failure_result": True,
                    "timeout": 15,
                }
            ]
            assert state["stages"]["credential_check"] == [
                {
                    "name": "seed-password",
                    "backends": ["authentik.core.auth.InbuiltBackend"],
                    "configure_flow": "seed-password-change",
                }
            ]
            assert state["grafana"]["client_id_matches_configured"] is True, state[
                "grafana"
            ]
            assert state["grafana"]["sub_mode"] == "user_email"
            assert state["grafana"]["property_mappings"] == ["seed-openid"]
            assert state["embedded_outpost"]["providers"] == ["sammasak-domain-gate"]
            assert (
                state["embedded_outpost"]["authentik_host"] == "https://auth.example/"
            )
            assert state["domain_gate"]["mode"] == "forward_domain"
            assert state["proxy_providers"] == [
                {
                    "name": "sammasak-domain-gate",
                    "mode": "forward_domain",
                    "skip_path_regex": [],
                    "unauthenticated_paths_empty": True,
                    "unauthenticated_paths_has_empty_line": False,
                    "intercept_header_auth": True,
                    "basic_auth_enabled": False,
                },
                {
                    "name": "seed-skip",
                    "mode": "proxy",
                    "skip_path_regex": ["^/public/.*", "^/healthz$"],
                    "unauthenticated_paths_empty": False,
                    "unauthenticated_paths_has_empty_line": False,
                    "intercept_header_auth": False,
                    "basic_auth_enabled": True,
                },
                {
                    "name": "seed-skip-blank",
                    "mode": "proxy",
                    "skip_path_regex": ["", ""],
                    "unauthenticated_paths_empty": False,
                    "unauthenticated_paths_has_empty_line": True,
                    "intercept_header_auth": True,
                    "basic_auth_enabled": False,
                },
                {
                    "name": "seed-skip-middle",
                    "mode": "proxy",
                    "skip_path_regex": ["^/a", "", "^/b"],
                    "unauthenticated_paths_empty": False,
                    "unauthenticated_paths_has_empty_line": True,
                    "intercept_header_auth": True,
                    "basic_auth_enabled": False,
                },
                {
                    "name": "seed-skip-trailing",
                    "mode": "proxy",
                    "skip_path_regex": ["^/a", ""],
                    "unauthenticated_paths_empty": False,
                    "unauthenticated_paths_has_empty_line": True,
                    "intercept_header_auth": True,
                    "basic_auth_enabled": False,
                },
            ], state["proxy_providers"]
            assert [b["stage"] for b in state["authentication_flow"]["bindings"]] == [
                "seed-identification",
                "seed-password",
                "seed-mfa",
                "default-authentication-login",
            ]
            assert (
                state["stages"]["identification"][0]["passwordless_flow"]
                == "seed-passwordless"
            )
            assert {
                "name": "seed-grafana",
                "enabled": False,
                "status": "error",
            }.items() <= next(
                b for b in state["blueprints"] if b["name"] == "seed-grafana"
            ).items()
            assert state["akadmin"] == {
                "exists": True,
                "is_active": True,
                "has_usable_password": True,
            }
            assert isinstance(state["setup"], bool)
            assert state["counts"]["users"] >= 1 and state["counts"]["groups"] >= 1
            apps = {a["slug"]: a for a in state["applications"]}
            assert sorted(apps) == [
                "grafana",
                "sammasak-domain-gate",
                "seed-broken",
                "seed-open",
            ]
            assert state["unbound_applications"] == ["seed-open"]
            broken = {a["username"]: a for a in apps["seed-broken"]["access"]}
            assert broken["seed-owner"]["allowed"] is False, broken
            assert broken["seed-owner"]["messages"] >= 1, broken
            assert ["seed-broken", "seed-owner"] in state["evaluations_with_messages"]
            assert not [
                e for e in state["evaluations_with_messages"] if e[0] != "seed-broken"
            ], state["evaluations_with_messages"]
            friend_grafana = next(
                a for a in apps["grafana"]["access"] if a["username"] == "seed-friend"
            )
            assert friend_grafana["allowed"] is False
            assert friend_grafana["messages"] == 0
            assert state["default_app_access"] is True
            assert apps["grafana"]["policy_engine_mode"] == "any"
            assert apps["grafana"]["bindings"] == [
                {
                    "order": 0,
                    "enabled": True,
                    "negate": False,
                    "target": "group",
                    "name": "seed-viewers",
                },
                {
                    "order": 10,
                    "enabled": True,
                    "negate": False,
                    "target": "policy",
                    "name": "seed-superusers",
                    "policy_type": "ExpressionPolicy",
                },
            ], apps["grafana"]["bindings"]
            assert apps["sammasak-domain-gate"]["bindings"] == [
                {
                    "order": 0,
                    "enabled": True,
                    "negate": True,
                    "target": "user",
                    "name": "seed-friend",
                },
                {
                    "order": 5,
                    "enabled": False,
                    "negate": False,
                    "target": "group",
                    "name": "seed-viewers",
                },
            ], apps["sammasak-domain-gate"]["bindings"]

            def admitted(slug):
                return {
                    a["username"]: [a["is_superuser"], a["type"], a["allowed"]]
                    for a in apps[slug]["access"]
                    if a["username"].startswith("seed-")
                }

            assert admitted("grafana") == {
                "seed-friend": [False, "external", False],
                "seed-owner": [True, "internal", True],
                "seed-viewer": [False, "internal", True],
            }, admitted("grafana")
            assert admitted("sammasak-domain-gate") == {
                "seed-friend": [False, "external", False],
                "seed-owner": [True, "internal", True],
                "seed-viewer": [False, "internal", True],
            }, admitted("sammasak-domain-gate")
            assert all(a["allowed"] for a in apps["seed-open"]["access"])
            groups = {g["name"]: g for g in state["groups"]}
            assert groups["seed-admins"] == {
                "name": "seed-admins",
                "is_superuser": False,
                "parents": ["seed-root"],
                "members": ["seed-owner"],
            }, groups["seed-admins"]
            assert groups["seed-root"]["is_superuser"] is True
            assert groups["seed-viewers"]["members"] == ["seed-gone", "seed-viewer"]
            print(json.dumps({"matching": "passed", "state": state}), flush=True)
            other = check(
                args.reader,
                package,
                env,
                secrets,
                "a-different-client-id",
                "a-different-client-secret",
            )
            assert other["grafana"]["client_id_matches_configured"] is False
            assert other["grafana"]["client_secret_matches_configured"] is False
            print(json.dumps({"different_client_id": "passed"}), flush=True)
            writable = run(sys.executable, [str(args.reader)], package, base_env)
            assert writable.returncode != 0 and "not read-only" in writable.stderr, (
                writable.stderr[-2000:]
            )
            print(json.dumps({"refuses_writable_session": "passed"}), flush=True)
            probe = run(sys.executable, ["-c", WRITE_PROBE], package, env)
            assert probe.returncode != 0 and "read-only transaction" in probe.stderr, (
                probe.stderr[-2000:]
            )
            from authentik.core.models import Group

            assert not Group.objects.filter(name="write-probe").exists()
            print(
                json.dumps({"write_under_read_only_session": "failed as required"}),
                flush=True,
            )
        except Exception as exc:
            log.flush()
            print(
                json.dumps({"fixture": "failed", "type": type(exc).__name__}),
                flush=True,
            )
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


if __name__ == "__main__":
    main()
