{ config, lib, ... }:
let
  leaves =
    options:
    let
      walk =
        path: opts:
        lib.concatLists (
          lib.mapAttrsToList (
            n: o:
            if lib.isOption o && (o.visible or true) == false then
              [ ]
            else if lib.isOption o then
              [
                {
                  name = lib.concatStringsSep "." (path ++ [ n ]);
                  description =
                    let
                      d = o.description or null;
                    in
                    if d == null || builtins.isString d then d else d.text or "";
                  files = map toString o.declarations;
                }
              ]
              ++ walk (path ++ [ n ]) (
                lib.filterAttrs (k: _: !lib.hasPrefix "_" k) (o.type.getSubOptions (path ++ [ n ]))
              )
            else if builtins.isAttrs o then
              walk (path ++ [ n ]) o
            else
              [ ]
          ) opts
        );
    in
    walk [ "sam" ] (options.sam or { }) ++ walk [ "homelab" ] (options.homelab or { });
  placeholders = [
    "todo"
    "fixme"
    "tbd"
    "xxx"
    "description"
    "none"
    "n/a"
  ];
  stripDots =
    s:
    let
      drop =
        l:
        if
          l != [ ]
          && lib.elem (lib.head l) [
            "."
            ":"
          ]
        then
          drop (lib.tail l)
        else
          l;
    in
    lib.concatStrings (lib.reverseList (drop (lib.reverseList (drop (lib.stringToCharacters s)))));
  poor =
    leaf:
    let
      d = lib.trim (if leaf.description == null then "" else leaf.description);
      own = lib.last (lib.splitString "." leaf.name);
      words = lib.filter (w: builtins.isString w && w != "") (builtins.split "[[:space:]]+" d);
    in
    if d == "" then
      (if leaf.description == null then "none" else "blank")
    else if
      lib.elem (lib.toLower (stripDots d)) (
        placeholders
        ++ [
          (lib.toLower own)
          (lib.toLower leaf.name)
        ]
      )
    then
      "placeholder"
    else if lib.length words < 3 || lib.stringLength d < 15 then
      "too short"
    else
      null;
  poorLeaves =
    ls:
    lib.listToAttrs (
      lib.concatMap (l: lib.optional (poor l != null) (lib.nameValuePair l.name (poor l))) ls
    );
  bool =
    extra:
    lib.mkOption (
      {
        type = lib.types.bool;
        default = false;
      }
      // extra
    );
  seeded = poorLeaves (
    leaves
      (lib.evalModules {
        modules = [
          {
            options = {
              sam = {
                seededUndescribed = bool { };
                seededEmpty = bool { description = " "; };
                seededTodo = bool { description = "TODO"; };
                seededOwnName = bool { description = "seededOwnName"; };
                seededHidden = bool { visible = false; };
              };
              homelab.seededDescribed = lib.mkOption {
                type = lib.types.attrsOf (
                  lib.types.submodule { options.port = lib.mkOption { type = lib.types.port; }; }
                );
                default = { };
                description = "Seeded: described itself, its submodule's port is not.";
              };
            };
          }
        ];
      }).options
  );
  lenovo = leaves config.flake.nixosConfigurations.lenovo.options;
  missing = poorLeaves lenovo;
  files = lib.listToAttrs (map (l: lib.nameValuePair l.name l.files) lenovo);
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        option-docs =
          assert lib.assertMsg
            (
              seeded == {
                "sam.seededUndescribed" = "none";
                "sam.seededEmpty" = "blank";
                "sam.seededTodo" = "placeholder";
                "sam.seededOwnName" = "placeholder";
                "homelab.seededDescribed.port" = "none";
              }
            )
            "option-docs: the seeded poor descriptions are not each reported, or a hidden one is: ${builtins.toJSON seeded}";
          assert lib.assertMsg (lib.length lenovo > 100)
            "option-docs: only ${toString (lib.length lenovo)} sam.*/homelab.* option leaves read from lenovo";
          assert lib.assertMsg (missing == { })
            "option-docs: option leaves without a real description: ${
              builtins.toJSON (
                lib.mapAttrs (n: why: [
                  why
                  files.${n}
                ]) missing
              )
            }";
          pkgs.writeText "option-docs" "${toString (lib.length lenovo)} sam.*/homelab.* option leaves on lenovo, each described\n";
      };
    };
}
