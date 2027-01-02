{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (config.sam.fleet) night;
  atNight = url: ''
    now=$(${pkgs.coreutils}/bin/date +%H:%M)
    if [[ ! "$now" < ${night.start} ${
      if night.start > night.end then "||" else "&&"
    } "$now" < ${night.end} ]]; then url=${lib.escapeShellArg url}; fi
  '';
in
{
  options.homelab.failurePages = lib.mkOption {
    type = lib.types.attrsOf (
      lib.types.submodule {
        options = {
          unit = lib.mkOption {
            type = lib.types.str;
            description = "The service whose failure starts the pager.";
          };
          message = lib.mkOption {
            type = lib.types.strMatching ''[^@"$`\\][^"$`\\]*'';
            description = "The page's text, quoted by the pager's script as is; a leading `@` would make curl post a file.";
          };
          url = lib.mkOption {
            type = lib.types.strMatching "https?://.+";
            default = config.sam.fleet.pageUrl;
            defaultText = lib.literalExpression "config.sam.fleet.pageUrl";
            description = "ntfy topic URL the page posts to.";
          };
          nightUrl = lib.mkOption {
            type = lib.types.nullOr (lib.types.strMatching "https?://.+");
            default = null;
            description = "ntfy topic URL the page posts to instead of `url` between sam.fleet.night's start and end; null posts to `url` at all hours.";
          };
        };
      }
    );
    default = { };
    description = "Each `<name>` is a `<name>-failed` oneshot, the OnFailure of `unit`, that posts `message` to `url`; define no other unit of that name, or the two merge.";
  };

  config = {
    sops = {
      secrets."ntfy/publish_token".sopsFile = ../../secrets/homelab/ntfy.yaml;
      templates."ntfy-publish.header" = {
        content = "Authorization: Bearer ${config.sops.placeholder."ntfy/publish_token"}\n";
        mode = "0400";
      };
    };

    systemd.services = lib.mkMerge (
      lib.mapAttrsToList (name: page: {
        ${page.unit}.onFailure = [ "${name}-failed.service" ];
        "${name}-failed" = {
          serviceConfig = {
            Type = "oneshot";
            DynamicUser = true;
            LoadCredential = [ "ntfy-auth:${config.sops.templates."ntfy-publish.header".path}" ];
          };
          script = ''
            url=${lib.escapeShellArg page.url}
            ${lib.optionalString (page.nightUrl != null) (atNight page.nightUrl)}
            ${pkgs.curl}/bin/curl -fsS -m 10 --retry 3 --retry-connrefused --retry-all-errors -H "Priority: high" -H @"$CREDENTIALS_DIRECTORY/ntfy-auth" -d "${page.message}" "$url"
          '';
        };
      }) config.homelab.failurePages
    );
    assertions = lib.concatLists (
      lib.mapAttrsToList (name: page: [
        {
          assertion = config.systemd.services.${page.unit}.serviceConfig ? ExecStart;
          message = "homelab.failurePages.${name}: ${page.unit}.service has no ExecStart, so it never fails and never pages.";
        }
        {
          assertion = page.url == config.sam.fleet.pageUrl;
          message = "homelab.failurePages.${name}: pages ${page.url}, not sam.fleet.pageUrl (${config.sam.fleet.pageUrl}), so the page misses the owner's topic.";
        }
      ]) config.homelab.failurePages
    );
  };
}
