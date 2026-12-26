"""Ask a fresh Authentik database, as three synthetic users, what its own application library lists and whether its
user interface renders for an external user."""

import argparse
from contextlib import redirect_stderr, redirect_stdout
import json
import os
import pathlib
import subprocess
import tempfile

USERS = {
    "fixture-owner": ("internal", "home-owners"),
    "fixture-friend": ("external", "home-friends"),
    "fixture-stranger": ("external", None),
}
APPS = {
    "chat": ["home-owners", "home-friends"],
    "grafana": ["home-owners"],
    "unbound": [],
}
LIBRARY_QUERY = {"page": 1, "page_size": 100, "only_with_launch_url": "true"}
DENIED = b"Interface can only be accessed by internal users"


def emit(value):
    print(json.dumps(value, default=str, sort_keys=True), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=pathlib.Path)
    parser.add_argument("runtime", type=pathlib.Path)
    parser.add_argument("postgres_bin", type=pathlib.Path)
    args = parser.parse_args()
    package = args.package.resolve()
    runtime = args.runtime.resolve()
    pg = args.postgres_bin.resolve()
    assert runtime.is_relative_to(pathlib.Path(tempfile.gettempdir()).resolve())
    assert runtime.is_dir() and not any(runtime.iterdir())
    runtime.chmod(0o700)
    blueprints = runtime / "blueprints"
    blueprints.mkdir()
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
            "AUTHENTIK_BLUEPRINTS_DIR": str(blueprints),
        }
    )
    os.chdir(package)
    import authentik

    assert pathlib.Path(authentik.__file__).resolve().is_relative_to(package)
    import django

    django.setup()
    from django.conf import settings

    db = settings.DATABASES["default"]
    assert db["HOST"] == str(runtime / "socket")
    assert db["NAME"] == "fixture" and db["USER"] == "fixture"
    assert not os.access("/run/postgresql", os.R_OK)
    assert not os.access("/run/secrets", os.R_OK)
    from django.core.management import call_command
    from django.db import connections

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
            import psycopg
            from lifecycle.system_migrations.install_id import (
                Migration as InstallIdMigration,
            )

            with psycopg.connect(
                host=str(socket), dbname="fixture", user="fixture", autocommit=True
            ) as bootstrap_connection:
                with bootstrap_connection.cursor() as cursor:
                    InstallIdMigration(cursor, bootstrap_connection).run()
            settings.TEST = True
            with redirect_stdout(log), redirect_stderr(log):
                call_command(
                    "migrate_schemas", shared=True, interactive=False, verbosity=0
                )
            emit({"synthetic_migrations": "passed", "session_cookie": "test-mode raw key"})
            from authentik.tenants.utils import get_current_tenant

            get_current_tenant().activate()
            probe()
        except Exception as exc:
            log.flush()
            emit({"library_probe": "error", "type": type(exc).__name__})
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


def seed():
    from authentik.brands.models import Brand
    from authentik.core.apps import Setup
    from authentik.core.models import Application, Group, User
    from authentik.policies.models import PolicyBinding

    Setup.set(True)
    Brand.objects.all().delete()
    brand = Brand.objects.create(domain="fixture.invalid", default=True)
    groups = {
        name: Group.objects.create(name=name) for name in ("home-owners", "home-friends")
    }
    users = {}
    for username, (kind, group) in USERS.items():
        user = User.objects.create(username=username, name=username, type=kind)
        if group:
            user.groups.add(groups[group])
        users[username] = user
    apps = {}
    for slug, bound in APPS.items():
        app = Application.objects.create(
            name=slug, slug=slug, meta_launch_url=f"https://{slug}.fixture.invalid/"
        )
        for order, group in enumerate(bound):
            PolicyBinding.objects.create(target=app, group=groups[group], order=order)
        apps[slug] = app
    return brand, groups, users, apps


def library(users):
    from django.core.cache import cache
    from django.test import Client
    from django.urls import reverse

    cache.clear()
    listed = {}
    for username, user in users.items():
        client = Client()
        client.force_login(user)
        response = client.get(reverse("authentik_api:application-list"), LIBRARY_QUERY)
        assert response.status_code == 200, (username, response.status_code)
        listed[username] = sorted(a["slug"] for a in response.json()["results"])
    return listed


def interface(user, name, **kwargs):
    from django.test import Client
    from django.urls import reverse

    path = reverse(f"authentik_core:{name}", kwargs=kwargs)
    client = Client()
    client.force_login(user)
    response = client.get(path)
    return {
        "status": response.status_code,
        "location": response.get("Location"),
        "denied": DENIED in response.content,
    }


def expect(name, observed, wanted):
    emit({name: observed})
    assert observed == wanted, (name, observed, wanted)


def probe():
    from authentik.core.apps import AppAccessWithoutBindings
    from authentik.policies.models import PolicyBinding

    brand, groups, users, apps = seed()
    expect(
        "library_unbound_open",
        library(users),
        {
            "fixture-owner": ["chat", "grafana", "unbound"],
            "fixture-friend": ["chat", "unbound"],
            "fixture-stranger": ["unbound"],
        },
    )
    AppAccessWithoutBindings.set(False)
    closed = {
        "fixture-owner": ["chat", "grafana"],
        "fixture-friend": ["chat"],
        "fixture-stranger": [],
    }
    expect("library_unbound_closed", library(users), closed)
    owner, friend = users["fixture-owner"], users["fixture-friend"]
    expect(
        "if_user_owner",
        interface(owner, "if-user"),
        {"status": 200, "location": None, "denied": False},
    )
    expect(
        "if_user_friend_no_default_app",
        interface(friend, "if-user"),
        {"status": 200, "location": None, "denied": True},
    )
    expect(
        "root_friend_no_default_app",
        interface(friend, "root-redirect"),
        {"status": 302, "location": "/if/user/", "denied": False},
    )
    brand.default_application = apps["chat"]
    brand.save()
    launch = "/application/launch/chat/"
    for name in ("root-redirect", "if-user", "if-admin"):
        expect(
            f"friend_default_app {name}",
            interface(friend, name),
            {"status": 302, "location": launch, "denied": False},
        )
    expect(
        "friend_launch",
        interface(friend, "application-launch", application_slug="chat"),
        {"status": 302, "location": "https://chat.fixture.invalid/", "denied": False},
    )
    expect(
        "if_user_owner_default_app",
        interface(owner, "if-user"),
        {"status": 200, "location": None, "denied": False},
    )
    PolicyBinding.objects.create(
        target=apps["grafana"], group=groups["home-friends"], order=9
    )
    try:
        expect("seeded_leak", library(users), closed)
    except AssertionError:
        emit({"seeded_leak_caught": True})
    else:
        raise AssertionError("a grafana binding to home-friends went unseen")


if __name__ == "__main__":
    main()
