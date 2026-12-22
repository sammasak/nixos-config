{ config, lib, ... }:
let
  placeholder = "held-by-the-host";
  hosts = lib.filterAttrs (_: c: c.services.devEnvironments.instances or { } != { }) (
    lib.mapAttrs (_: h: h.config) config.flake.nixosConfigurations
  );
  under = root: p: p == root || lib.hasPrefix "${lib.removeSuffix "/" root}/" p;
  overlaps = a: b: under a b || under b a;
  guestRoots = [
    "/run/secrets"
    "/run/secrets.d"
    "/run/secrets-for-users"
    "/run/credentials"
  ];
  taskFiles = [
    "check"
    "prompt.md"
    "spec.env"
  ];
  flagsOk =
    roots: n:
    lib.all (
      f:
      lib.elem f (map (x: "--load-credential=${x}:/run/agents/${n}/${x}") taskFiles)
      || (
        !lib.any (r: lib.hasInfix r f) roots
        && !lib.any (x: lib.hasPrefix x f) [
          "--bind"
          "--tmpfs"
          "--overlay"
          "--load-credential"
          "--set-credential"
        ]
      )
    );
  sourceOf = lc: lib.concatStringsSep ":" (lib.tail (lib.splitString ":" lc));
  pathOf = m: lib.head (lib.splitString ":" m);

  hostFacts =
    h: c:
    let
      dev = c.services.devEnvironments;
      instances = lib.attrValues dev.instances;
      egress = lib.mapAttrsToList (name: s: s // { inherit name; }) dev.egress;
      declared = lib.sort lib.lessThan (
        lib.concatMap (s: lib.mapAttrsToList (n: p: "${n}:${p}") s.secrets) (
          lib.filter (s: lib.any s.for instances || lib.elem s.name dev.hostEgress) egress
        )
      );
      loaded = lib.sort lib.lessThan (
        c.systemd.services.dev-env-egress.serviceConfig.LoadCredential or [ ]
      );
      hostRoots = guestRoots ++ map sourceOf loaded;
      guestFacts =
        w:
        let
          n = w.name;
          ct = c.containers.${n};
          g = ct.config;
          gets = s: lib.any (x: x.name == s && x.for w) egress;
          sources = [
            g.environment.variables
            g.environment.sessionVariables
            (g.home-manager.users.${dev.user}.home.sessionVariables or { })
          ];
          binds = lib.mapAttrsToList (p: b: {
            guest = pathOf (b.mountPoint or p);
            inherit (b) hostPath;
          }) ct.bindMounts;
          unit = c.systemd.services."container@${n}".serviceConfig or { };
          held = v: lib.all (src: !(src ? ${v}) || src.${v} == placeholder) sources;
          set = v: lib.any (src: src ? ${v}) sources && held v;
        in
        {
          "${h}: ${n} binds no host secret or credential path" = lib.all (
            b: b.hostPath != null && !lib.any (overlaps b.hostPath) hostRoots
          ) binds;
          "${h}: ${n} mounts nothing at /run/secrets or /run/credentials" = lib.all (
            p: !lib.any (overlaps p) guestRoots
          ) (map (b: b.guest) binds ++ map pathOf ct.tmpfs ++ lib.attrNames g.fileSystems);
          "${h}: ${n}'s nspawn flags bind, mount or pass no path or credential but its own task files" =
            flagsOk hostRoots n
              ct.extraFlags;
          "${h}: container@${n} loads no credential" =
            !lib.any (k: unit ? ${k}) [
              "LoadCredential"
              "LoadCredentialEncrypted"
              "SetCredential"
              "SetCredentialEncrypted"
              "BindPaths"
              "BindReadOnlyPaths"
            ];
          "${h}: ${n} declares no sops secret or template" =
            g.sops.secrets or { } == { } && g.sops.templates or { } == { };
          "${h}: ${n}'s tmpfiles create nothing under /run/secrets" = lib.all (
            r: !lib.hasInfix "/run/secrets" r && !lib.hasInfix "/run/credentials" r
          ) g.systemd.tmpfiles.rules;
          "${h}: ${n}'s environment names no secret or credential path" = lib.all (
            src: lib.all (v: !lib.any (r: lib.hasInfix r (toString v)) guestRoots) (lib.attrValues src)
          ) sources;
          "${h}: ${n}'s CLAUDE_CODE_OAUTH_TOKEN, GH_TOKEN and CODEX_API_KEY are the placeholder" =
            held "CLAUDE_CODE_OAUTH_TOKEN" && held "GH_TOKEN" && held "CODEX_API_KEY";
          "${h}: ${n} gets the anthropic placeholder with its egress" =
            !gets "anthropic" || set "CLAUDE_CODE_OAUTH_TOKEN";
          "${h}: ${n} gets the GitHub placeholder with its egress" = !gets "github" || set "GH_TOKEN";
          "${h}: ${n} gets the Codex placeholder and its host's openai site with its egress" =
            !gets "openai"
            ||
              set "CODEX_API_KEY"
              &&
                g.environment.variables.OPENAI_BASE_URL or null
                == "http://${ct.hostAddress}:${toString dev.egress.openai.port}/v1";
          "${h}: ${n}'s pi key is the placeholder" =
            !gets "gateway" || g.home-manager.users.${dev.user}.sam.pi.apiKey or null == placeholder;
        };
    in
    {
      "${h}: dev-env-egress loads exactly the egress secrets its instances declare" =
        declared != [ ] && loaded == declared;
    }
    // lib.concatMapAttrs (_: guestFacts) dev.instances;

  facts = {
    "a host declares worker guests" = hosts != { };
    "a slot's own task files pass as credentials" = flagsOk guestRoots "agent1" (
      map (x: "--load-credential=${x}:/run/agents/agent1/${x}") taskFiles
    );
    "a credential from /run/secrets, /run/credentials, a sops path, another slot or another file is refused" =
      !lib.any (f: flagsOk (guestRoots ++ [ "/run/secrets.d/1" ]) "agent1" [ f ]) [
        "--load-credential=check:/run/secrets/llm_gateway_pi_key"
        "--load-credential=check:/run/credentials/dev-env-egress.service/claude_oauth_token"
        "--load-credential=spec.env:/run/secrets.d/1/llm_gateway_pi_key"
        "--load-credential=spec.env:/run/agents/agent2/spec.env"
        "--load-credential=token:/run/agents/agent1/token"
        "--load-credential=check:/run/agents/agent1/../../secrets/llm_gateway_pi_key"
        "--set-credential=check:x"
      ];
  }
  // lib.concatMapAttrs hostFacts hosts
  // lib.mapAttrs' (
    h: c:
    lib.nameValuePair
      "${h}: the openai site serves no guest and loads no key until secrets/codex/api-key.yaml exists"
      (
        builtins.pathExists ../secrets/codex/api-key.yaml
        ||
          !lib.any (c.services.devEnvironments.egress.openai.for or (_: false)) (
            lib.attrValues c.services.devEnvironments.instances
          )
          && !lib.any (lib.hasPrefix "codex_api_key:") (
            c.systemd.services.dev-env-egress.serviceConfig.LoadCredential or [ ]
          )
      )
  ) hosts
  // hostFacts "acer-swift with a Codex key" keyed.config;
  keyed = config.flake.nixosConfigurations.acer-swift.extendModules {
    modules = [
      {
        services.devEnvironments.egress.openai = {
          for = lib.mkForce (i: lib.elem "claude" i.headlessAgents);
          secrets.codex_api_key = lib.mkForce "/run/secrets/codex_api_key";
        };
      }
    ];
  };
  failed = lib.attrNames (lib.filterAttrs (_: ok: !ok) facts);
in
{
  perSystem =
    { pkgs, system, ... }:
    {
      checks = lib.optionalAttrs (system == "x86_64-linux") {
        guest-secrets =
          assert lib.assertMsg (failed == [ ]) "guest-secrets: ${lib.concatStringsSep "; " failed}";
          pkgs.writeText "guest-secrets" (builtins.toJSON facts);
      };
    };
}
