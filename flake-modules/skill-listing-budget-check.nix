{
  config,
  lib,
  inputs,
  ...
}:
let
  budget = 7287;
  instructionCeilings = {
    "CLAUDE.md" = 19147;
    "AGENTS.md" = 2604;
  };
  instructionFiles = lib.attrNames instructionCeilings;
  instructionTexts = lib.genAttrs instructionFiles (f: builtins.readFile (../. + "/${f}"));
  overCeiling =
    texts: lib.filter (f: lib.stringLength texts.${f} > instructionCeilings.${f}) instructionFiles;
  instructionBytes = lib.mapAttrs (_: lib.stringLength) instructionTexts;
  seededMissed = lib.filter (
    f:
    !lib.elem f (
      overCeiling (
        instructionTexts
        // {
          ${f} = lib.concatStrings (lib.replicate (instructionCeilings.${f} + 1) "x");
        }
      )
    )
  ) instructionFiles;
  recipes = lib.concatMap (
    l:
    let
      m = builtins.match "([a-z][a-z0-9-]*)[^:]*:([^=].*)?" l;
    in
    lib.optional (m != null) (lib.head m)
  ) (lib.splitString "\n" (builtins.readFile ../Justfile));
  recipeRefs =
    file:
    map
      (m: {
        inherit file;
        name = if lib.elemAt m 1 != null then lib.elemAt m 1 else lib.elemAt m 2;
      })
      (
        lib.filter lib.isList (
          builtins.split "(`just ([a-z][a-z0-9-]*)|\njust ([a-z][a-z0-9-]*)( +[A-Z<[]|\n))" (
            builtins.readFile file
          )
        )
      );
  unknownRecipes = lib.filter (r: !lib.elem r.name recipes) (
    recipeRefs ../CLAUDE.md ++ recipeRefs ../AGENTS.md
  );
  slotHosts = [
    "msi-ms7758"
    "acer-swift"
    "asus-b460m"
  ];
  guestPlugins = [ "rust-analyzer-lsp@claude-plugins-official" ];
  skills = lib.attrNames (
    lib.filterAttrs (_: type: type == "directory") (builtins.readDir "${inputs.skills}/skills")
  );
  descriptionOf =
    name:
    let
      lines = lib.splitString "\n" (builtins.readFile "${inputs.skills}/skills/${name}/SKILL.md");
      end = lib.lists.findFirstIndex (l: l == "---") null (lib.tail lines);
      front = if lib.head lines == "---" && end != null then lib.take end (lib.tail lines) else [ ];
      found = lib.filter (lib.hasPrefix "description:") front;
      raw = lib.trim (lib.removePrefix "description:" (lib.head found));
      quote = lib.findFirst (q: lib.hasPrefix q raw) null [
        "\""
        "'"
      ];
      closed = lib.stringLength raw >= 2 && lib.hasSuffix quote raw;
      unquoted = if quote == null then raw else lib.substring 1 (lib.stringLength raw - 2) raw;
    in
    if
      lib.length found == 1
      && raw != ""
      && !lib.hasPrefix ">" raw
      && !lib.hasPrefix "|" raw
      && (quote == null || closed)
    then
      unquoted
    else
      null;
  lengths = lib.genAttrs skills (
    n:
    let
      d = descriptionOf n;
    in
    if d == null then null else lib.stringLength d
  );
  unread = lib.attrNames (lib.filterAttrs (_: v: v == null) lengths);
  total = lib.foldl' (a: b: a + b) 0 (lib.filter (v: v != null) (lib.attrValues lengths));
  slots = lib.concatMap (
    host:
    let
      c = config.flake.nixosConfigurations.${host}.config;
    in
    map (n: {
      name = "${host}/${n}";
      plugins = lib.attrNames (
        lib.filterAttrs (
          _: on: on
        ) c.containers.${n}.config.home-manager.users.lukas.programs.claude-code.settings.enabledPlugins
      );
    }) (lib.attrNames (lib.filterAttrs (_: g: g.config ? home-manager) c.containers))
  ) slotHosts;
  wrongSlots = lib.filter (s: s.plugins != guestPlugins) slots;
  failures =
    lib.optional (unread != [ ])
      "no single-line description in the frontmatter of skills/${lib.concatStringsSep ", skills/" unread}/SKILL.md"
    ++
      lib.optional (total > budget)
        "the skills input's descriptions sum to ${toString total} characters, above the budget of ${toString budget}: ${builtins.toJSON lengths}"
    ++ map (
      r: "${baseNameOf r.file} names `just ${r.name}`, which is no Justfile recipe of ${toString recipes}"
    ) unknownRecipes
    ++ lib.optional (
      slots == [ ]
    ) "no slot guest on ${toString slotHosts} to read the enabled plugins of"
    ++ map (
      s: "slot ${s.name} enables ${builtins.toJSON s.plugins}, want ${builtins.toJSON guestPlugins}"
    ) wrongSlots
    ++ map (
      f:
      "${f} is ${toString instructionBytes.${f}} bytes, above its ceiling of ${
        toString instructionCeilings.${f}
      }"
    ) (overCeiling instructionTexts)
    ++ map (
      f: "seeded: ${f} one byte over its ceiling of ${toString instructionCeilings.${f}} did not fail"
    ) seededMissed;
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        skill-listing-budget = pkgs.runCommand "skill-listing-budget" { } (
          if failures == [ ] then
            "echo ${lib.escapeShellArg "${toString (lib.length skills)} skill descriptions sum to ${toString total} of ${toString budget} characters; slots ${toString (map (s: s.name) slots)} enable ${toString guestPlugins} alone; instruction files ${builtins.toJSON instructionBytes} bytes of ceilings ${builtins.toJSON instructionCeilings}, one byte over fails; CLAUDE.md's and AGENTS.md's just commands name recipes"} > $out"
          else
            ''
              echo ${lib.escapeShellArg (lib.concatStringsSep "\n" failures)} >&2
              exit 1
            ''
        );
      };
    };
}
