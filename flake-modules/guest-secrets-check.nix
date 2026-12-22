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
          codex = builtins.fromTOML (
            builtins.unsafeDiscardStringContext (
              g.home-manager.users.${dev.user}.home.file.".codex/config.toml".text or ""
            )
          );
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
          "${h}: ${n}'s Codex calls its host's openai site with the placeholder key" =
            !gets "openai"
            ||
              set "CODEX_API_KEY"
              && !codex ? openai_base_url
              && codex.model_provider or null == "host"
              &&
                codex.model_providers.host or null == {
                  name = "the host's openai egress";
                  base_url = "http://${ct.hostAddress}:${toString dev.egress.openai.port}/v1";
                  env_key = "CODEX_API_KEY";
                };
          "${h}: ${n}'s pi key is the placeholder" =
            !gets "gateway" || g.home-manager.users.${dev.user}.sam.pi.apiKey or null == placeholder;
        };
    in
    {
      "${h}: dev-env-egress loads exactly the egress secrets its instances declare, each from its own source" =
        declared != [ ]
        && loaded == declared
        && lib.all (
          lc: toString (sourceOf lc) == toString ((credentials c).${lib.head (lib.splitString ":" lc)} or "")
        ) loaded;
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
  // lib.concatMapAttrs inertFacts config.flake.nixosConfigurations
  // {
    "a host has headless claude instances to sign Codex calls for" = keyed != { };
  }
  // lib.concatMapAttrs keyedFacts keyed;
  credentials = c: {
    claude_oauth_token = c.sops.secrets.claude_oauth_token.path or null;
    codex_api_key = c.sops.secrets.codex_api_key.path or null;
    llm_gateway_pi_key = c.sops.secrets.llm_gateway_pi_key.path or null;
    ntfy_publish_token = c.sops.secrets."ntfy/publish_token".path or null;
    "gh-hosts.yml" = c.sam.workers.ghHostsFile;
    pi_lane_key = "/run/agents-lane/pi-lane-key";
    pi_ticket_key = "/run/agents-lane/pi-ticket-key";
    pi_ticket_prepare_key = "/run/agents-lane/pi-ticket-key";
  };
  inertFacts =
    h: os:
    let
      c = os.config;
      dev = c.services.devEnvironments;
      fw = c.networking.firewall;
    in
    {
      "${h}: no Codex key is committed, so no instance gets the openai site, its key or its port" =
        !lib.any dev.egress.openai.for (lib.attrValues dev.instances)
        && !lib.elem "openai" dev.hostEgress
        && !c.sops.secrets ? codex_api_key
        && !lib.elem dev.egress.openai.port (
          fw.allowedTCPPorts ++ lib.concatMap (i: i.allowedTCPPorts) (lib.attrValues fw.interfaces)
        )
        && !lib.any (lib.hasPrefix "codex_api_key:") (
          c.systemd.services.dev-env-egress.serviceConfig.LoadCredential or [ ]
        );
    };
  codexKey = builtins.toFile "codex-api-key.yaml" "codex_api_key: not-a-key\n";
  keyed =
    lib.mapAttrs
      (
        h: _:
        (config.flake.nixosConfigurations.${h}.extendModules {
          modules = [ { sam.workers.codexKeyFile = codexKey; } ];
        }).config
      )
      (
        lib.filterAttrs (
          _: c:
          lib.any (i: lib.elem "claude" i.headlessAgents) (
            lib.attrValues c.services.devEnvironments.instances
          )
        ) hosts
      );
  openaiSite = ''
    @odd vars_regexp {http.request.orig_uri} ^[^?]*(%|//|\\|/\.\.?(/|\?|$))
    handle @odd {
      respond 403
    }
    @other not path_regexp ^/v1/(responses|models)(/|$)
    respond @other 403
    reverse_proxy https://api.openai.com {
      header_up Host {upstream_hostport}
      header_up Authorization "Bearer {file./run/credentials/dev-env-egress.service/codex_api_key}"
      header_up -Cookie
      header_up -OpenAI-Organization
      header_up -OpenAI-Project
      flush_interval -1
    }
  '';
  keyedFacts =
    h: c:
    let
      h' = "${h} with a Codex key";
      failing = map (a: a.message) (lib.filter (a: !a.assertion) c.assertions);
      secret = c.sops.secrets.codex_api_key or { };
    in
    {
      "${h'}: every assertion holds${lib.concatMapStrings (m: " -- ${m}") failing}" = failing == [ ];
      "${h'}: codex_api_key is decrypted from sam.workers.codexKeyFile and restarts the proxy" =
        secret.sopsFile or null == codexKey && secret.restartUnits or [ ] == [ "dev-env-egress.service" ];
      "${h'}: its openai site sends only /v1/responses and /v1/models to api.openai.com, signed with codex_api_key" =
        c.services.devEnvironments.egress.openai.site { name = "dev1"; } == openaiSite;
      "${h'}: the guests' veths reach its openai port" =
        lib.elem c.services.devEnvironments.egress.openai.port
          c.networking.firewall.interfaces."ve-+".allowedTCPPorts;
    }
    // hostFacts h' c;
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
