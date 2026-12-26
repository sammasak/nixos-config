{ config, lib, ... }:
let
  acer = config.flake.nixosConfigurations.acer-swift.config;
  services = acer.systemd.services;
  package = services.authentik-worker.serviceConfig.WorkingDirectory;
  python = lib.head (lib.splitString " " services.authentik-migrate.serviceConfig.ExecStart);
  authentikConfig = acer.environment.etc."authentik/config.yml".source;
  script = ../scripts/test-authentik-blueprints-apply.py;
  seedName = "zz-seed.yaml";
  linkName = "zz-link.yaml";
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        authentik-blueprints-apply =
          let
            seed = pkgs.writeText seedName ''
              version: 1
              metadata:
                name: Seeded unresolved Find
              entries:
                - model: authentik_providers_proxy.proxyprovider
                  identifiers:
                    name: seeded-unresolved-find
                  attrs:
                    name: seeded-unresolved-find
                    authorization_flow: !Find [authentik_flows.flow, [slug, no-such-flow]]
                    invalidation_flow: !Find [authentik_flows.flow, [slug, default-invalidation-flow]]
                    mode: forward_single
                    external_host: https://seed.invalid
            '';
          in
          pkgs.runCommand "authentik-blueprints-apply"
            {
              nativeBuildInputs = [
                pkgs.ruff
                pkgs.jq
              ];
            }
            ''
              export HOME="$TMPDIR/home" PYTHONDONTWRITEBYTECODE=1 AUTHENTIK_LOG_LEVEL=warning
              mkdir -p "$HOME" "$TMPDIR/tree" "$TMPDIR/seeded" "$TMPDIR/seeded-runtime" "$TMPDIR/linked" "$TMPDIR/linked-runtime"
              ruff check --isolated --no-cache --select E4,E7,E9,F,B ${script}
              run() {
                ${python} -I ${script} ${package} "$TMPDIR/$1" ${acer.services.postgresql.package}/bin "$2"
              }
              dir=$(jq -er .blueprints_dir ${authentikConfig})
              run tree "$dir" > tree.jsonl || {
                cat tree.jsonl
                exit 1
              }
              cp -r "$dir" "$TMPDIR/seeded/blueprints"
              chmod -R u+w "$TMPDIR/seeded"
              cp ${seed} "$TMPDIR/seeded/blueprints/custom/${seedName}"
              if run seeded-runtime "$TMPDIR/seeded/blueprints" > seeded.jsonl; then
                cat tree.jsonl seeded.jsonl
                echo "authentik-blueprints-apply: the seeded unresolved !Find applied" >&2
                exit 1
              fi
              grep -F '"invalid": "custom/${seedName}"' seeded.jsonl | grep -F "Serializer errors {'authorization_flow'" > /dev/null &&
                grep -Fx '{"failed": ["custom/${seedName}"]}' seeded.jsonl || {
                cat seeded.jsonl
                exit 1
              }
              mkdir -p "$TMPDIR/unlocked" "$TMPDIR/unlocked-runtime"
              cp -r "$dir" "$TMPDIR/unlocked/blueprints"
              chmod -R u+w "$TMPDIR/unlocked"
              lock="$TMPDIR/unlocked/blueprints/custom/user-settings-lock.yaml"
              sed -i '/can-change-/s/: false$/: true/' "$lock"
              [ "$(grep -c 'can-change-.*: true$' "$lock")" = 2 ] || {
                echo "authentik-blueprints-apply: the unlocked seed does not grant both changes" >&2
                exit 1
              }
              if run unlocked-runtime "$TMPDIR/unlocked/blueprints" > unlocked.jsonl; then
                cat unlocked.jsonl
                echo "authentik-blueprints-apply: username and email changes allowed by the brand passed" >&2
                exit 1
              fi
              grep -Fx '{"user_settings_wrong": {"email": true, "name": true, "username": true}}' unlocked.jsonl || {
                cat unlocked.jsonl
                exit 1
              }
              cp -r "$dir" "$TMPDIR/linked/blueprints"
              chmod -R u+w "$TMPDIR/linked"
              ln -s ${seed} "$TMPDIR/linked/blueprints/custom/${linkName}"
              if run linked-runtime "$TMPDIR/linked/blueprints" > linked.jsonl; then
                cat tree.jsonl seeded.jsonl linked.jsonl
                echo "authentik-blueprints-apply: a blueprint symlinked out of the directory passed" >&2
                exit 1
              fi
              grep -Fx '{"outside": ["custom/${linkName}"]}' linked.jsonl || {
                cat linked.jsonl
                exit 1
              }
              cat tree.jsonl seeded.jsonl linked.jsonl
              touch "$out"
            '';
      };
    };
}
