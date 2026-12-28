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
  openWebuiName = "open-webui.yaml";
  openWebui = ../modules/homelab/authentik/blueprints/custom/open-webui.yaml;
  gateName = "domain-gate.yaml";
  gate = ../modules/homelab/authentik/blueprints/custom/domain-gate.yaml;
  openWebuiGateOpen = acer.sops.secrets ? "authentik/open_webui_oidc_client_secret";
  googleName = "google.yaml";
  google = ../modules/homelab/authentik/blueprints/custom/google.yaml;
  googleGateOpen =
    acer.sops.secrets ? "authentik/google_oauth_client_id"
    && acer.sops.secrets ? "authentik/google_oauth_client_secret";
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
                ${python} -I ${script} ${package} "$TMPDIR/$1" ${acer.services.postgresql.package}/bin "$2" "''${@:3}"
              }
              dir=$(jq -er .blueprints_dir ${authentikConfig})
              run tree "$dir" > tree.jsonl || {
                cat tree.jsonl
                exit 1
              }
              grep -Fx '{"default_app_access": true, "unbound_applications": []}' tree.jsonl || {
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
              if [ -e "$dir/custom/${openWebuiName}" ]; then present=true; else present=false; fi
              [ "$present" = ${lib.boolToString openWebuiGateOpen} ] || {
                echo "authentik-blueprints-apply: custom/${openWebuiName} present=$present on acer, its secret gate open=${lib.boolToString openWebuiGateOpen}" >&2
                exit 1
              }
              mkdir -p "$TMPDIR/owui" "$TMPDIR/owui-runtime" "$TMPDIR/unbound" "$TMPDIR/unbound-runtime"
              cp -r "$dir" "$TMPDIR/owui/blueprints"
              chmod -R u+w "$TMPDIR/owui"
              cp ${openWebui} "$TMPDIR/owui/blueprints/custom/${openWebuiName}"
              run owui-runtime "$TMPDIR/owui/blueprints" > owui.jsonl || {
                cat owui.jsonl
                exit 1
              }
              grep -Fx '{"assistant_owners": ["claude-coordinator", "sammasak"]}' owui.jsonl &&
                grep -Fx '{"assistant_owners_after_reapply": ["claude-coordinator", "sammasak"]}' owui.jsonl &&
                grep -Fx '{"open_webui_access": {"coordinator": true, "hand-added": false, "outsider": false, "owner": true, "superuser": false}}' owui.jsonl || {
                cat owui.jsonl
                exit 1
              }
              mkdir -p "$TMPDIR/ownerless-runtime" "$TMPDIR/swapped" "$TMPDIR/swapped-runtime"
              if run ownerless-runtime "$TMPDIR/owui/blueprints" --seed no-owner > ownerless.jsonl; then
                cat ownerless.jsonl
                echo "authentik-blueprints-apply: open-webui applied with no user sammasak" >&2
                exit 1
              fi
              grep -F '"invalid": "custom/${openWebuiName}"' ownerless.jsonl | grep -F "Serializer errors {'users'" > /dev/null &&
                grep -Fx '{"assistant_owners": null}' ownerless.jsonl &&
                grep -Fx '{"failed": ["custom/${openWebuiName}"]}' ownerless.jsonl || {
                cat ownerless.jsonl
                exit 1
              }
              cp -r "$dir" "$TMPDIR/swapped/blueprints"
              chmod -R u+w "$TMPDIR/swapped"
              sed 's/\[username, sammasak\]/[username, claude-coordinator]/' ${openWebui} > "$TMPDIR/swapped/blueprints/custom/${openWebuiName}"
              [ "$(grep -c 'username, claude-coordinator' "$TMPDIR/swapped/blueprints/custom/${openWebuiName}")" = 2 ] || {
                echo "authentik-blueprints-apply: the swapped seed does not name the coordinator twice" >&2
                exit 1
              }
              if run swapped-runtime "$TMPDIR/swapped/blueprints" > swapped.jsonl; then
                cat swapped.jsonl
                echo "authentik-blueprints-apply: open-webui without the owner passed" >&2
                exit 1
              fi
              grep -Fx '{"assistant_owners_wrong": ["claude-coordinator"]}' swapped.jsonl || {
                cat swapped.jsonl
                exit 1
              }
              cp -r "$dir" "$TMPDIR/unbound/blueprints"
              chmod -R u+w "$TMPDIR/unbound"
              sed '/model: authentik_policies.policybinding/,$d' ${openWebui} > "$TMPDIR/unbound/blueprints/custom/${openWebuiName}"
              if [ "$(grep -c policybinding ${openWebui})" != 1 ] || grep -q policybinding "$TMPDIR/unbound/blueprints/custom/${openWebuiName}"; then
                echo "authentik-blueprints-apply: the unbound seed still holds a policy binding" >&2
                exit 1
              fi
              if run unbound-runtime "$TMPDIR/unbound/blueprints" > unbound.jsonl; then
                cat owui.jsonl unbound.jsonl
                echo "authentik-blueprints-apply: open-webui without its group binding passed" >&2
                exit 1
              fi
              grep -Fx '{"open_webui_access_wrong": {"coordinator": true, "hand-added": true, "outsider": true, "owner": true, "superuser": true}}' unbound.jsonl || {
                cat unbound.jsonl
                exit 1
              }
              mkdir -p "$TMPDIR/gateless" "$TMPDIR/gateless-runtime"
              cp -r "$dir" "$TMPDIR/gateless/blueprints"
              chmod -R u+w "$TMPDIR/gateless"
              sed '/model: authentik_policies.policybinding/,$d' ${gate} > "$TMPDIR/gateless/blueprints/custom/${gateName}"
              if [ "$(grep -c policybinding ${gate})" != 4 ] || grep -q policybinding "$TMPDIR/gateless/blueprints/custom/${gateName}"; then
                echo "authentik-blueprints-apply: the gateless seed still holds a policy binding" >&2
                exit 1
              fi
              if run gateless-runtime "$TMPDIR/gateless/blueprints" > gateless.jsonl; then
                cat gateless.jsonl
                echo "authentik-blueprints-apply: the domain gate without its bindings passed" >&2
                exit 1
              fi
              grep -Fx '{"default_app_access": true, "unbound_applications": ["sammasak-domain-gate"]}' gateless.jsonl || {
                cat gateless.jsonl
                exit 1
              }
              if [ -e "$dir/custom/${googleName}" ]; then present=true; else present=false; fi
              [ "$present" = ${lib.boolToString googleGateOpen} ] || {
                echo "authentik-blueprints-apply: custom/${googleName} present=$present on acer, its secret gate open=${lib.boolToString googleGateOpen}" >&2
                exit 1
              }
              if [ "$present" = true ]; then
                grep -F '"google_source": ' tree.jsonl | jq -e '.google_source | .provider_type == "google" and .user_matching_mode == "identifier" and .identification_sources == ["google"] and .consumer_key == "isolated-google-client-id" and .consumer_secret == "isolated-google-client-secret"' > /dev/null &&
                  grep -F '"google_new_user": ' tree.jsonl | jq -e '.google_new_user | .superuser == false and .groups == [] and .admitted_groups == [] and .access == [] and .flow == "google-source-enrollment"' > /dev/null &&
                  grep -Fx '{"google_same_email": {"owner_connections": 0, "owner_unchanged": true, "signed_in_as": null, "twin_connections": [], "users_created": 0}}' tree.jsonl &&
                  grep -F '"google_linked": ' tree.jsonl | jq -e '.google_linked | .linked_to == ["sammasak"] and .returning_as == "sammasak" and .other_identifier_as == null and .owner_unchanged' > /dev/null &&
                  grep -Fx '{"google_new_user_settings": {"email": false, "name": true, "username": false}}' tree.jsonl &&
                  grep -F '"google_mfa": ' tree.jsonl | jq -e '.google_mfa | .challenge == ["ak-stage-authenticator-validate"] and .signed_in_before_code == null and .after_wrong_code[1] == null and .after_code == ["xak-flow-redirect", "sammasak"]' > /dev/null &&
                  grep -F '"google_source": ' tree.jsonl | jq -e '.google_source.authentication_stages[0] == [30, "default-authentication-mfa-validation", true]' > /dev/null || {
                  cat tree.jsonl
                  exit 1
                }
              else
                grep -F '"google_absent": ' tree.jsonl || {
                  cat tree.jsonl
                  exit 1
                }
              fi
              mkdir -p "$TMPDIR/nogoogle" "$TMPDIR/nogoogle-runtime" "$TMPDIR/emaillink" "$TMPDIR/emaillink-runtime" "$TMPDIR/admitted-runtime" "$TMPDIR/mfaskip-runtime"
              cp -r "$dir" "$TMPDIR/nogoogle/blueprints"
              chmod -R u+w "$TMPDIR/nogoogle"
              rm -f "$TMPDIR/nogoogle/blueprints/custom/${googleName}"
              run nogoogle-runtime "$TMPDIR/nogoogle/blueprints" > nogoogle.jsonl || {
                cat nogoogle.jsonl
                exit 1
              }
              grep -F '"google_absent": ' nogoogle.jsonl | jq -e '.google_absent | .oauth_sources == [] and .identification_sources == [] and .password_sign_in.user == "fixture-password"' > /dev/null || {
                cat nogoogle.jsonl
                exit 1
              }
              cp -r "$dir" "$TMPDIR/emaillink/blueprints"
              chmod -R u+w "$TMPDIR/emaillink"
              cp ${google} "$TMPDIR/emaillink/blueprints/custom/${googleName}"
              if run emaillink-runtime "$TMPDIR/emaillink/blueprints" --seed google-email-link > emaillink.jsonl; then
                cat emaillink.jsonl
                echo "authentik-blueprints-apply: a Google source matching users by email passed" >&2
                exit 1
              fi
              grep -F '"google_same_email_wrong": ' emaillink.jsonl | jq -e '.google_same_email_wrong | .signed_in_as == "sammasak" and .twin_connections == ["sammasak"]' > /dev/null || {
                cat emaillink.jsonl
                exit 1
              }
              if run admitted-runtime "$TMPDIR/emaillink/blueprints" --seed google-admitted-group > admitted.jsonl; then
                cat admitted.jsonl
                echo "authentik-blueprints-apply: a Google enrolment into an admitted group passed" >&2
                exit 1
              fi
              grep -F '"google_new_user_wrong": ' admitted.jsonl | jq -e '.google_new_user_wrong | .admitted_groups == ["grafana-viewers"] and (.access | index("grafana") != null)' > /dev/null || {
                cat admitted.jsonl
                exit 1
              }
              if run mfaskip-runtime "$TMPDIR/emaillink/blueprints" --seed google-mfa-skip > mfaskip.jsonl; then
                cat mfaskip.jsonl
                echo "authentik-blueprints-apply: a Google sign-in past the MFA stage passed" >&2
                exit 1
              fi
              grep -F '"google_mfa_wrong": ' mfaskip.jsonl | jq -e '.google_mfa_wrong | .flow == "default-source-authentication" and .signed_in_before_code == "sammasak"' > /dev/null || {
                cat mfaskip.jsonl
                exit 1
              }
              cat tree.jsonl seeded.jsonl linked.jsonl owui.jsonl ownerless.jsonl swapped.jsonl unbound.jsonl gateless.jsonl nogoogle.jsonl emaillink.jsonl admitted.jsonl mfaskip.jsonl
              touch "$out"
            '';
        authentik-restore-rehearsal =
          let
            from = {
              inherit package python;
            };
            to = {
              inherit package python;
            };
          in
          pkgs.runCommand "authentik-restore-rehearsal"
            {
              nativeBuildInputs = [
                pkgs.ruff
                pkgs.jq
              ];
            }
            ''
              export HOME="$TMPDIR/home" PYTHONDONTWRITEBYTECODE=1 AUTHENTIK_LOG_LEVEL=warning
              mkdir -p "$HOME" "$TMPDIR/source-runtime"
              ruff check --isolated --no-cache --select E4,E7,E9,F,B ${script}
              dir=$(jq -er .blueprints_dir ${authentikConfig})
              pgbin=${acer.services.postgresql.package}/bin
              ${from.python} -I ${script} ${from.package} "$TMPDIR/source-runtime" "$pgbin" "$dir" \
                --dump-to "$TMPDIR/backup" > source.jsonl || {
                cat source.jsonl
                exit 1
              }
              restore() {
                mkdir -p "$TMPDIR/$1-runtime"
                ${to.python} -I ${script} ${to.package} "$TMPDIR/$1-runtime" "$pgbin" "$dir" \
                  --restore-from "$TMPDIR/backup" "''${@:2}" > "$1.jsonl"
              }
              restore restored || {
                cat source.jsonl restored.jsonl
                exit 1
              }
              grep -Fx '{"restore_differences": []}' restored.jsonl &&
                grep -Fx '{"restore_decisions_identical": true}' restored.jsonl &&
                [ "$(grep -c '"idempotent": true' restored.jsonl)" = 1 ] || {
                cat restored.jsonl
                exit 1
              }
              if restore dropped --seed drop-membership; then
                cat dropped.jsonl
                echo "authentik-restore-rehearsal: a restore that lost the ARTEX operator's group passed" >&2
                exit 1
              fi
              grep -Fx '{"restore_differences": [["access", "sammasak-domain-gate", "isolated-persona-artex-operator", true, false]]}' dropped.jsonl || {
                cat dropped.jsonl
                exit 1
              }
              if restore future --seed future-migration; then
                cat future.jsonl
                echo "authentik-restore-rehearsal: a dump migrated past this release was not refused" >&2
                exit 1
              fi
              grep -Fx '{"downgrade_refused": ["authentik_core.9999_from_a_newer_release"]}' future.jsonl || {
                cat future.jsonl
                exit 1
              }
              cat source.jsonl restored.jsonl dropped.jsonl future.jsonl
              touch "$out"
            '';
      };
    };
}
