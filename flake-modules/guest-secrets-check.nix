{ config, lib, ... }:
let
  placeholder = "held-by-the-host";
  hosts = lib.filterAttrs (_: c: c.services.devEnvironments.instances or { } != { }) (
    lib.mapAttrs (_: withPkgs) config.flake.nixosConfigurations
  );
  withPkgs = h: h.config // { inherit (h) pkgs; };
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
  nameOf = lc: lib.head (lib.splitString ":" lc);
  segments = p: lib.tail (lib.splitString "/" p);
  plain =
    p:
    lib.hasPrefix "/" p
    && !lib.any (
      s:
      lib.elem s [
        ""
        "."
        ".."
      ]
    ) (segments p);
  bindsOk =
    roots:
    lib.all (
      b:
      b.hostPath != null
      && plain b.hostPath
      && !lib.any (overlaps b.hostPath) (
        roots
        ++ [
          "/proc"
          "/sys"
        ]
      )
    );
  copying =
    roots:
    lib.filter (
      l:
      lib.any (r: lib.hasInfix r l) roots
      ||
        lib.any
          (
            w:
            lib.elem ".." (segments w)
            || lib.any (overlaps "/${lib.concatStringsSep "/" (lib.subtractLists [ "" "." ] (segments w))}") roots
          )
          (
            lib.filter (w: lib.isString w && lib.hasPrefix "/" w) (
              builtins.split "[[:space:]]+" (lib.replaceStrings [ "%t" ] [ "/run" ] l)
            )
          )
    );
  tmpfiles =
    c:
    c.systemd.tmpfiles.rules
    ++ lib.concatLists (
      lib.concatMap (lib.mapAttrsToList (
        p: lib.mapAttrsToList (t: e: "${t} ${p} ${toString (e.argument or "")}")
      )) (lib.attrValues c.systemd.tmpfiles.settings)
    );
  githubSecrets = map (k: "github_egress_${k}") githubKeys;
  githubKeys = [
    "token"
    "basic"
  ];
  naming =
    units:
    lib.attrNames (
      lib.filterAttrs (
        _: u:
        lib.hasInfix "github_egress_" (
          builtins.unsafeDiscardStringContext (
            builtins.toJSON (
              map (k: u.${k} or null) [
                "serviceConfig"
                "environment"
                "script"
                "preStart"
                "postStart"
                "preStop"
                "postStop"
              ]
            )
          )
        )
      ) units
    );
  rootOnly = s: s.owner or null == "root" && s.group or null == "root" && s.mode or null == "0400";
  identities =
    c:
    c.sops.age.sshKeyPaths
    ++ lib.optional (c.sops.age.keyFile != null) c.sops.age.keyFile
    ++ c.sops.gnupg.sshKeyPaths;
  fromFile =
    file:
    lib.filterAttrs (
      _: s:
      let
        f = toString (s.sopsFile or "");
      in
      file != null && f == toString file || lib.hasSuffix "/secrets/github/egress.yaml" f
    );
  holding =
    render: marks: templates:
    lib.attrNames (
      lib.filterAttrs (
        _: t: toString t.file != render t || lib.any (m: lib.hasInfix m t.content) marks
      ) templates
    );
  handed =
    u:
    lib.filter (p: p != "") (
      map sourceOf (
        lib.concatMap (k: lib.toList (u.serviceConfig.${k} or [ ])) [
          "LoadCredential"
          "LoadCredentialEncrypted"
        ]
      )
      ++ map (f: lib.removePrefix "-" (toString f)) (lib.toList (u.serviceConfig.EnvironmentFile or [ ]))
      ++ map (b: lib.head (builtins.match "[-+]*([^:]*).*" b)) (
        lib.concatMap
          (k: lib.concatMap (b: lib.splitString " " (toString b)) (lib.toList (u.serviceConfig.${k} or [ ])))
          [
            "BindPaths"
            "BindReadOnlyPaths"
          ]
      )
    );
  reaching =
    roots: units:
    lib.attrNames (lib.filterAttrs (_: u: lib.any (p: lib.any (overlaps p) roots) (handed u)) units);
  sealed =
    user: unit:
    unit.DynamicUser or false
    && !lib.elem (unit.User or "") [
      user
      "root"
    ]
    && !unit ? EnvironmentFile
    && unit.ExecStartPre or [ ] == [ ]
    && lib.all (
      lc:
      lib.any (r: lib.hasPrefix r (sourceOf lc)) [
        "/run/secrets/"
        "/run/agents-lane/"
      ]
      && !lib.elem ".." (lib.splitString "/" (sourceOf lc))
    ) (unit.LoadCredential or [ ]);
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
      hostRoots = guestRoots ++ map sourceOf loaded ++ identities c;
      fromEgress = lib.attrNames (fromFile c.sam.workers.ghTokenFile c.sops.secrets);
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
          "${h}: ${n} binds no host secret, credential path or sops identity" =
            identities c != [ ] && bindsOk hostRoots binds;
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
    assert lib.throwIf (
      c.sam.workers.ghTokenFile == null
      && dev.egress ? github
      && (lib.any dev.egress.github.for instances || lib.elem "github" dev.hostEgress)
    ) "guest-secrets: ${h}: ${dev.egress.github.missing}" true;
    {
      "${h}: dev-env-egress loads exactly the egress secrets its instances declare, each from its own source" =
        declared != [ ]
        && loaded == declared
        && lib.all (lc: toString (sourceOf lc) == toString ((credentials c).${nameOf lc} or "")) loaded;
      "${h}: GitHub's token is the two secrets of sam.workers.ghTokenFile, each loaded by the proxy" =
        lib.all (n: c.sops.secrets ? ${n} && lib.elem n (map nameOf loaded))
          githubSecrets;
      "${h}: with the proxy's GitHub site on 127.0.0.1, ${dev.user}'s environment names no GitHub token and Home Manager writes it no gh file" =
        let
          hm = c.home-manager.users.${dev.user};
        in
        !lib.elem "github" dev.hostEgress
        ||
          lib.all
            (
              src:
              !lib.any (v: src ? ${v}) [
                "GH_TOKEN"
                "GH_ENTERPRISE_TOKEN"
                "GITHUB_TOKEN"
              ]
            )
            [
              c.environment.variables
              c.environment.sessionVariables
              hm.home.sessionVariables
            ]
          && !lib.any (lib.hasPrefix "gh/") (lib.attrNames hm.xdg.configFile);
      "${h}: no sops secret but those two is read from sam.workers.ghTokenFile, or from the egress file by its repository path, and no sops template holds one or is a file not rendered from its content" =
        lib.all (n: lib.elem n githubSecrets) fromEgress
        &&
          holding (t: toString (c.pkgs.writeText t.name t.content)) (map (
            n: c.sops.placeholder.${n}
          ) fromEgress) c.sops.templates == [ ];
      "${h}: no tmpfiles rule or setting names a GitHub secret, a directory above one, a sops generation or the proxy's credentials" =
        copying (
          map (n: c.sops.secrets.${n}.path) fromEgress
          ++ [
            "/run/secrets.d"
            dev.paths.egress.credentials
          ]
        ) (tmpfiles c) == [ ];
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
    "a bind of a GitHub secret, the proxy's credentials, a directory above them or no host path is refused" =
      !lib.any (b: bindsOk (guestRoots ++ [ "/run/secrets.d/1/github_egress_token" ]) [ b ]) [
        { hostPath = "/run/secrets/github_egress_token"; }
        { hostPath = "/run/secrets.d/1"; }
        { hostPath = "/run/credentials/dev-env-egress.service"; }
        { hostPath = "/run"; }
        { hostPath = null; }
      ];
    "a bind of a host's sops identity, or of a directory above it, is refused" =
      !lib.any
        (
          b:
          bindsOk
            [
              "/etc/ssh/ssh_host_ed25519_key"
              "/var/lib/sops-nix/key.txt"
            ]
            [ b ]
        )
        [
          { hostPath = "/etc/ssh"; }
          { hostPath = "/etc/ssh/ssh_host_ed25519_key"; }
          { hostPath = "/var/lib/sops-nix"; }
          { hostPath = "/var"; }
        ];
    "a bind whose host path has an empty, . or .. segment, or lies under /proc or /sys, is refused" =
      !lib.any
        (
          b:
          bindsOk
            [
              "/etc/ssh/ssh_host_ed25519_key"
              "/run/secrets"
            ]
            [ b ]
        )
        [
          { hostPath = "/etc//ssh"; }
          { hostPath = "/etc/./ssh"; }
          { hostPath = "/run/./secrets"; }
          { hostPath = "/proc/1/root/run/secrets/github_egress_token"; }
          { hostPath = "/home/lukas/../../run/secrets"; }
          { hostPath = "/sys"; }
          { hostPath = "run/secrets"; }
        ]
      && bindsOk [ "/etc/ssh/ssh_host_ed25519_key" ] [ { hostPath = "/home/lukas/dev1"; } ];
    "a secret read from the GitHub file under another name, a template holding a GitHub secret and a template given as a file are named" =
      lib.attrNames (
        fromFile "/stub/github-egress.yaml" {
          gh_pane.sopsFile = "/stub/github-egress.yaml";
          gh_copy.sopsFile = "/nix/store/x-source/secrets/github/egress.yaml";
          claude_oauth_token.sopsFile = "/nix/store/x-source/secrets/claude/oauth.yaml";
        }
      ) == [
        "gh_copy"
        "gh_pane"
      ]
      &&
        holding (t: "/rendered/${t.content}") [ "<SOPS:1:PLACEHOLDER>" ] {
          "gh.env" = {
            content = "GH_TOKEN=<SOPS:1:PLACEHOLDER>";
            file = "/rendered/GH_TOKEN=<SOPS:1:PLACEHOLDER>";
          };
          "other.env" = {
            content = "KEY=<SOPS:2:PLACEHOLDER>";
            file = "/rendered/KEY=<SOPS:2:PLACEHOLDER>";
          };
          "file.env" = {
            content = "";
            file = "/nix/store/x-gh.env";
          };
        } == [
          "file.env"
          "gh.env"
        ];
    "a tmpfiles line that copies or links a GitHub secret, all of /run/secrets, a sops generation or the proxy's credentials, under any spelling, is named" =
      let
        lines = [
          "C /home/lukas/.gh-token 0400 lukas users - /run/secrets/github_egress_token"
          "L+ /home/lukas/secrets - - - - /run/secrets"
          "C /home/lukas/gen - - - - /run/secrets.d/7/github_egress_token"
          "C /home/lukas/creds - - - - /run/credentials/dev-env-egress.service"
          "C\t/home/lukas/t\t-\t-\t-\t-\t%t/./secrets//github_egress_token"
          "C /home/lukas/up - - - - /run/user/../secrets/github_egress_token"
        ];
      in
      copying
        [
          "/run/secrets/github_egress_token"
          "/run/secrets.d"
          "/run/credentials/dev-env-egress.service"
        ]
        (
          lines
          ++ [
            "d /run/agents 0755 root root -"
            "C /etc/claude-token 0400 root root - /run/secrets/claude_oauth_token"
          ]
        ) == lines;
    "a secret its owner, its group or anyone but root could read is refused" =
      !lib.any rootOnly [
        {
          owner = "lukas";
          group = "root";
          mode = "0400";
        }
        {
          owner = "root";
          group = "users";
          mode = "0400";
        }
        {
          owner = "root";
          group = "root";
          mode = "0440";
        }
        { }
      ];
    "a proxy that runs as the host user or root, reads an environment file, a home, a user's runtime directory or a path climbing out of /run/secrets, or copies its credentials out first is refused" =
      sealed "lukas" {
        DynamicUser = true;
        User = "dev-env-egress";
        LoadCredential = [ "github_egress_token:/run/secrets/github_egress_token" ];
      }
      && !lib.any (sealed "lukas") [
        {
          DynamicUser = true;
          User = "lukas";
        }
        {
          DynamicUser = true;
          User = "root";
        }
        { User = "dev-env-egress"; }
        {
          DynamicUser = true;
          EnvironmentFile = "/run/secrets/github_egress_token";
        }
        {
          DynamicUser = true;
          LoadCredential = [ "token:/home/lukas/.config/gh/hosts.yml" ];
        }
        {
          DynamicUser = true;
          LoadCredential = [ "token:/run/user/1000/gh/hosts.yml" ];
        }
        {
          DynamicUser = true;
          LoadCredential = [ "token:/run/secrets/../../home/lukas/.config/gh/hosts.yml" ];
        }
        {
          DynamicUser = true;
          ExecStartPre = [ "/bin/copy-the-token" ];
        }
      ];
    "a second unit that loads a GitHub secret, or names one in its script, is named as its reader" =
      naming {
        a.serviceConfig.LoadCredential = [ "x:/run/secrets/github_egress_token" ];
        b.script = "cat /run/credentials/dev-env-egress.service/github_egress_basic";
        c.serviceConfig.ExecStart = "/bin/true";
      } == [
        "a"
        "b"
      ];
    "a unit handed all of /run/secrets, a sops generation's copy, the proxy's credentials or a GitHub secret, as a credential, an environment file or a bind, is named as reached" =
      reaching
        [
          "/run/secrets/github_egress_token"
          "/run/secrets.d"
          "/run/credentials/dev-env-egress.service"
        ]
        {
          a.serviceConfig.LoadCredential = [ "s:/run/secrets" ];
          b.serviceConfig.LoadCredential = "x:/run/secrets.d/7/gh";
          c.serviceConfig.LoadCredentialEncrypted = [ "x:/run/credentials/dev-env-egress.service/gh" ];
          d.serviceConfig.EnvironmentFile = "-/run/secrets/github_egress_token";
          g.serviceConfig.BindReadOnlyPaths = [ "-/run/credentials/dev-env-egress.service:/x:rbind" ];
          i.serviceConfig.BindPaths = "/var/lib/i +/run/secrets.d:/y";
          j.serviceConfig.BindReadOnlyPaths = [ "/etc/resolv.conf" ];
          e.serviceConfig = {
            LoadCredential = [
              "claude_oauth_token:/run/secrets/claude_oauth_token"
              "from-the-credential-store"
            ];
            EnvironmentFile = [ "/etc/default/e" ];
          };
          f.serviceConfig.ExecStart = "/bin/true";
        } == [
        "a"
        "b"
        "c"
        "d"
        "g"
        "i"
      ];
    "the hosts that sign Codex calls are the four slot hosts, each with a GitHub instance" =
      lib.attrNames keyed == [
        "acer-swift"
        "asus-b460m"
        "lenovo"
        "msi-ms7758"
      ]
      && lib.all (
        c: lib.any (i: i.egress.github.repos != [ ]) (lib.attrValues c.services.devEnvironments.instances)
      ) (lib.attrValues keyed);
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
    github_egress_token = c.sops.secrets.github_egress_token.path or null;
    github_egress_basic = c.sops.secrets.github_egress_basic.path or null;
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
  egressKey = builtins.toFile "github-egress.yaml" "";
  keyed =
    lib.mapAttrs
      (
        h: _:
        withPkgs (
          config.flake.nixosConfigurations.${h}.extendModules {
            modules = [
              {
                sam.workers = {
                  codexKeyFile = codexKey;
                  ghTokenFile = egressKey;
                };
              }
            ];
          }
        )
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
      h' = "${h} with a Codex key and a GitHub egress secret";
      failing = config.flake.nixosConfigurations.lenovo._module.args.failedAssertions c;
      secret = c.sops.secrets.codex_api_key or { };
      dev = c.services.devEnvironments;
      unit = c.systemd.services.dev-env-egress.serviceConfig;
      hostUser = c.users.users.${dev.user};
      signs =
        text:
        lib.all (n: lib.hasInfix "{file.${dev.paths.egress.credentials}/${n}}" text) githubSecrets
        && !lib.hasInfix "{file.${dev.paths.egress.private}" text;
    in
    {
      "${h'}: the GitHub token and its basic form are decrypted from sam.workers.ghTokenFile's token and basic, root's alone at their default paths, and restart the proxy" =
        lib.all (
          k:
          let
            s = c.sops.secrets."github_egress_${k}" or { };
          in
          s.sopsFile or null == egressKey
          && s.key or null == k
          && rootOnly s
          && s.path or null == "/run/secrets/github_egress_${k}"
          && s.restartUnits or [ ] == [ "dev-env-egress.service" ]
        ) githubKeys;
      "${h'}: the proxy loads them as its own credentials, runs as neither ${dev.user} nor root, and reads no home, environment file or extracted copy" =
        sealed dev.user unit
        && lib.all (n: lib.elem n (map nameOf (unit.LoadCredential or [ ]))) githubSecrets
        && unit.ProtectHome or null == true;
      "${h'}: dev-env-egress is the only unit, system or user, whose own options name a GitHub secret (a script in the store is not read: ADR 0099's reader assertion)" =
        naming c.systemd.services == [ "dev-env-egress" ] && naming c.systemd.user.services == [ ];
      "${h'}: dev-env-egress is the only system unit handed a GitHub secret, a directory above one, a sops generation or the proxy's credentials as a credential, an environment file or a bind" =
        reaching (
          map (n: c.sops.secrets.${n}.path) githubSecrets
          ++ [
            "/run/secrets.d"
            dev.paths.egress.credentials
          ]
        ) c.systemd.services == [ "dev-env-egress" ];
      "${h'}: ${dev.user} is not root and not in root's group" =
        hostUser.uid != 0 && hostUser.group != "root" && !lib.elem "root" hostUser.extraGroups;
      "${h'}: its GitHub sites, the host's own on 127.0.0.1 too, sign with the two credential files and nothing from the proxy's private directory" =
        signs (
          dev.egress.github.site {
            name = "dev1";
            egress.github.repos = [ "o/r" ];
          }
        )
        && signs (dev.egress.github.site { name = "host"; })
        && signs dev.egressSites;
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
