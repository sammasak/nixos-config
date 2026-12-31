{
  config,
  lib,
  options,
  pkgs,
  ...
}:
let
  renderer = pkgs.openWebuiSettings;
  inherit (renderer) registry;
  inherit (config.homelab.assistant) settings;
  entries = registry.settings // registry.nested;
  out = renderer.render {
    inherit settings;
    secretFiles = { };
  };
  peel =
    v:
    if v._type or null == "merge" then
      lib.concatMap peel v.contents
    else if v._type or null == "if" then
      lib.optionals v.condition (peel v.content)
    else if
      lib.elem (v._type or null) [
        "override"
        "order"
      ]
    then
      peel v.content
    else
      [ v ];
  unit = options.systemd.services.valueMeta.attrs.assistant.configuration.options or { };
  others =
    opt:
    lib.filter (d: d.file != toString ./assistant-settings.nix) (
      unit.${opt}.definitionsWithLocations or [ ]
    );
  assigned =
    s:
    lib.concatMap (
      t:
      let
        q = lib.elem (lib.substring 0 1 t) [
          "\""
          "'"
        ];
        m = builtins.match "([A-Za-z_][A-Za-z0-9_]*)=.*" (
          if q then lib.substring 1 (lib.stringLength t - 2) t else t
        );
      in
      lib.optional (m != null) (lib.head m)
    ) (lib.concatMap lib.toList (lib.filter lib.isList (builtins.split ''("[^"]*"|'[^']*'|[^ ]+)'' s)));
  raw =
    if out.environment == { } then
      [ ]
    else
      lib.unique (
        lib.concatMap (
          d: lib.concatMap (e: lib.filter (n: peel e.${n} != [ ]) (lib.attrNames e)) (peel d.value)
        ) (others "environment")
        ++ lib.concatMap (
          d:
          lib.concatMap assigned (
            lib.concatMap lib.toList (lib.concatMap (x: peel (x.Environment or [ ])) (peel d.value))
          )
        ) (others "serviceConfig")
      );
  clash = lib.intersectLists (lib.attrNames out.environment) raw;
  declared = lib.filter (
    k:
    let
      p = lib.splitString "." k;
    in
    lib.isOption (lib.attrByPath p null renderer.options.settings)
    && lib.attrByPath p null settings != null
  ) (lib.attrNames entries);
  twice = lib.filter (k: lib.elem (lib.head entries.${k}.env) clash) declared;
in
{
  options.homelab.assistant.settings = renderer.options.settings;

  config = lib.mkIf config.homelab.assistant.enable (
    lib.mkMerge [
      {
        assertions = [
          {
            assertion = registry.version == pkgs.openWebui.version;
            message = "homelab.assistant.settings: the fork's settings registry describes Open WebUI ${registry.version}, the package is ${pkgs.openWebui.version}.";
          }
          {
            assertion = out.inline == [ ];
            message = "homelab.assistant.settings holds secrets inline: ${toString out.inline}.";
          }
          {
            assertion = out.incompatible == [ ];
            message = "homelab.assistant.settings: ${lib.concatStringsSep "; " out.incompatible}.";
          }
          {
            assertion = clash == [ ];
            message = "homelab.assistant.settings declares ${toString twice}, whose environment variable ${toString clash} assistant.service also sets raw; keep each setting in one place.";
          }
        ];
      }
      (lib.mkIf (out.managed != [ ]) {
        systemd.services.assistant.environment = out.environment // {
          OPEN_WEBUI_MANAGED_CONFIG = "${pkgs.writeText "open-webui-managed.json" (
            builtins.toJSON out.managed
          )}";
        };
      })
    ]
  );
}
