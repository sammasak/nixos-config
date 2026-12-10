{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.sam.workers;
  guestClaude = "2.1.311";
  workLocks = "/run/work-locks";
  dev = config.services.devEnvironments;
  profile = config.sam.profile;
  user = profile.username;
  inherit (dev.paths) home creds;
  onGithub = i: i.egress.github.repos != [ ];
  segments = p: lib.filter (s: s != "" && s != ".") (lib.splitString "/" (toString p));
  sshDir = segments (dirOf dev.paths.clientKey);
  reachesSshDir =
    p:
    let
      s = segments p;
    in
    lib.elem ".." s || lib.lists.hasPrefix s sshDir || lib.lists.hasPrefix sshDir s;
  ownRefs = i: i.egress.github.ownRefs or null != null;
  refsHeld = lib.filter ownRefs (lib.attrValues dev.instances);
  heldRepos = repoRegex (lib.unique (lib.concatMap (i: i.egress.github.repos) refsHeld));
  filterSocket = "/run/exec-pool-push-filter/filter.sock";
  filterMetrics = "/run/exec-pool-push-filter-metrics";
  pushSocket = "/run/dev-env-egress/.push.sock";
  repoRegex = repos: "(?i:${lib.concatMapStringsSep "|" lib.escapeRegex repos})";
  filterRoute =
    i:
    lib.optionalString (ownRefs i) (
      "\n"
      + lib.removeSuffix "\n" ''
        @receive path_regexp (?i)git-receive-pack
        @pulls {
          path_regexp (?i)^/repos/${repoRegex i.egress.github.repos}/pulls/?$
          method POST
        }
        # msi's forward would otherwise pass another repository's to acer, which holds them to its own list alone
        @otherPulls {
          path_regexp (?i)^/repos/[^/]+/[^/]+/pulls/?$
          method POST
        }
        handle @receive {
          reverse_proxy unix/${filterSocket} {
            header_up X-Pool-Slot ${i.name}
            flush_interval -1
          }
        }
        handle @pulls {
          reverse_proxy unix/${filterSocket} {
            header_up X-Pool-Slot ${i.name}
          }
        }
        handle @otherPulls {
          respond 403
        }
        ${graphqlRoute i.name}
        ${issuesRoute (repoRegex i.egress.github.repos) i.name}
      ''
    );
  issuesPath = repos: "^/repos/${repos}/issues(/[0-9]+(/labels)?)?/?$";
  issuesRoute = repos: slot: ''
    # an issue's labels: an authorizing one is the owner's alone (nixos-config#1224), so the filter reads them
    @issues {
      path_regexp (?i)${issuesPath repos}
      method POST PATCH
    }
    @repoLabels {
      path_regexp (?i)^/repos/[^/]+/[^/]+/labels(/.*)?$
      method POST PATCH PUT DELETE
    }
    handle @repoLabels {
      respond 403
    }
    handle @issues {
      ${
        if slot == null then
          "respond 403"
        else
          ''
            reverse_proxy unix/${filterSocket} {
              header_up X-Pool-Slot ${slot}
            }
          ''
      }
    }
  '';
  graphqlRoute = slot: ''
    @graphql {
      path /graphql
      method POST
    }
    handle @graphql {
      reverse_proxy unix/${filterSocket} {
        header_up X-Pool-Slot ${slot}
      }
    }
  '';
  githubToken = "${dev.paths.egress.private}/github-token";
  githubRewrite."http://127.0.0.1:${toString dev.egress.github.port}/".insteadOf = [
    "https://github.com/"
    "git@github.com:"
    "ssh://git@github.com/"
  ];
  hostName = config.networking.hostName;
  dnsLan =
    lib.findFirst (p: p.port == 53 && p.lan && p.host != null)
      (throw "sam.workers: no lan port-53 entry with a host in sam.fleet.public")
      config.sam.fleet.public;
  dnsHost = dnsLan.host;
  dnsVeth =
    lib.findFirst
      (p: p.host == dnsHost && p.port == dnsLan.port && p.proto == dnsLan.proto && p.interface != null)
      (throw "sam.workers: sam.fleet.public has no interface entry for ${dnsHost}'s guests on port ${toString dnsLan.port}/${dnsLan.proto}")
      config.sam.fleet.public;
  guestsResolveHere = dev.running != [ ] && dnsHost == hostName;
  oddMatcher = "@odd vars_regexp {http.request.orig_uri} (?i)%(2f|5c|2e|25)|(^|/)\\.\\.?(/|\\?|$)|//|\\\\";
  githubSite =
    i:
    let
      repos = repoRegex i.egress.github.repos;
    in
    ''
      # what Caddy matches is the decoded path, what GitHub gets is the raw one: refuse anything they could read apart
      ${oddMatcher}
      # the owner's token administers the repository: none of that, on any listed repo
      @admin path_regexp (?i)^/repos/[^/]+/[^/]+/(rulesets|branches/.+/protection|collaborators|keys|hooks|transfer|actions/(secrets|variables|runners|permissions)|dependabot/secrets|codespaces/secrets|environments|invitations)(/.*)?$
      @adminRepo {
        path_regexp ^/repos/[^/]+/[^/]+/?$
        method PATCH PUT DELETE
      }
      handle @odd {
        respond 403
      }
      handle @admin {
        respond 403
      }
      handle @adminRepo {
        respond 403
      }${filterRoute i}${lib.optionalString (!ownRefs i) ("\n" + issuesRoute repos null)}
      @git {
        path_regexp ^/${repos}(\.git)?/(info/refs|git-upload-pack|git-receive-pack)$
        method GET POST
      }
      @read {
        path_regexp ^/repos/${repos}(/.*)?$
        method GET HEAD
      }
      # what an agent does to a repository: issues, comments and pull requests, an issue's labels through the filter
      # above. Merges, refs, contents, workflows, releases, the repository's labels and the rest stay off, and reviews
      # too (an approval would be the owner's).
      @write {
        path_regexp ^/repos/${repos}/(issues(/[0-9]+(/(comments|labels|assignees))?|/comments/[0-9]+)?|pulls(/[0-9]+(/(comments|requested_reviewers))?|/comments/[0-9]+)?)/?$
        method POST PATCH
      }
      # any other repository: a fetch alone, sent without our token, so GitHub serves only what is public
      @publicRefs {
        path_regexp ^/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/info/refs$
        method GET
        expression `{query} == "service=git-upload-pack"`
      }
      @publicPack {
        path_regexp ^/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+/git-upload-pack$
        method POST
      }
      handle @git {
        ${upstream "https://github.com" "Basic {file.${githubToken}.basic}"}
      }
      handle @publicRefs {
        ${unsigned}
      }
      handle @publicPack {
        ${unsigned}
      }
      handle @read {
        ${upstream "https://api.github.com" "token {file.${githubToken}}"}
      }
      handle @write {
        ${upstream "https://api.github.com" "token {file.${githubToken}}"}
      }
      ${lib.optionalString i.egress.github.graphql ''
        @graphql {
          path /graphql
          method POST
        }
        handle @graphql {
          ${upstream "https://api.github.com" "bearer {file.${githubToken}}"}
        }
      ''}
      handle {
        respond 403
      }
    '';
  refuseOddPath = ''
    @odd vars_regexp {http.request.orig_uri} ^[^?]*(%|//|\\|/\.\.?(/|\?|$))
    handle @odd {
      respond 403
    }'';
  unsigned = ''
    reverse_proxy https://github.com {
      header_up Host {upstream_hostport}
      header_up -Authorization
      header_up -Cookie
      flush_interval -1
    }
  '';
  headless = a: i: lib.elem a i.headlessAgents;
  runtimeHosts = lib.sort lib.lessThan (
    lib.mapAttrsToList (name: h: h.hostDir or name) (
      lib.filterAttrs (_: h: lib.elem "runtime-host" h.roles)
        (import ../../flake-modules/hosts.nix).configurations.nixos
    )
  );
  sameHosts = names: lib.sort lib.lessThan names == runtimeHosts;
  upstream = url: auth: ''
    reverse_proxy ${url} {
      header_up Host {upstream_hostport}
      header_up Authorization "${auth}"
      header_up -Cookie
      flush_interval -1
    }
  '';
  githubTokenFromHosts = pkgs.writeShellApplication {
    name = "dev-env-egress-github-token";
    runtimeInputs = [
      pkgs.coreutils
      pkgs.gawk
    ];
    text = ''
      tok=$(awk '/^[^ ]/ { gh = $0 == "github.com:" } gh && sub(/^ +oauth_token: */, "") { print; exit }' "$CREDENTIALS_DIRECTORY/gh-hosts.yml")
      [[ -n $tok ]] || echo "no github.com oauth_token in the gh hosts.yml (a keyring login?): GitHub calls go unsigned" >&2
      umask 077
      printf '%s' "$tok" > ${githubToken}
      printf 'x-access-token:%s' "$tok" | base64 -w0 > ${githubToken}.basic
    '';
  };

  noVerifyGuard = pkgs.writeShellApplication {
    name = "no-verify-guard";
    runtimeInputs = [
      pkgs.jq
      pkgs.gnugrep
      pkgs.gnused
    ];
    text = ''
      s=$(jq -r '.tool_input.command // ""' | sed -z "s/'[^']*'/Q/g; s/\"[^\"]*\"/Q/g")
      if grep -qE 'git[[:space:]]+([^|&;]+[[:space:]]+)?push([[:space:]][^|&;]*)?[[:space:]]--no-verify([[:space:]]|$)|git[[:space:]]+([^|&;]*[[:space:]])?-c[[:space:]]*core\.hooksPath' <<<"$s"; then
        echo "BLOCKED: a push that skips the pre-push gate (--no-verify, core.hooksPath) is not allowed in an environment." >&2
        exit 2
      fi
    '';
  };

  fleetGuest =
    { devEnvironment, ... }@os:
    let
      bound = n: lib.elem n devEnvironment.credentials;
    in
    {
      imports = [
        ../core/system.nix
        ../programs/cli/herdr/options.nix
        ../programs/cli/claude-code/options.nix
        ../programs/cli/cli-tools/options.nix
        ../core/agent-assertions.nix
        ../core/users.nix
        ../core/packages.nix
        ../core/ssh-known-hosts.nix
        ./nested-sandbox.nix
      ]
      ++ cfg.guestModules;

      _module.args.pkgs = lib.mkForce (
        pkgs
        // {
          claude-code = pkgs.claude-code.override {
            manifest = {
              version = guestClaude;
              platforms.linux-x64 = {
                binary = "claude.zst";
                checksum = "d0c00b80761f3030f34cf0812266f6c6f8210ff9af7242f7c6c76c5600499caf";
              };
            };
          };
        }
      );
      assertions = [
        {
          assertion = os.config.nixpkgs.overlays == [ ];
          message = "A worker guest shares the host's nixpkgs instance, so its nixpkgs.overlays are ignored: put overlays on the host (modules/workers/default.nix).";
        }
        {
          assertion = lib.versionOlder pkgs.claude-code.version guestClaude;
          message = "The pinned nixpkgs carries claude-code ${pkgs.claude-code.version}, at or past the guests' ${guestClaude}: drop the guest claude-code override in modules/workers/default.nix.";
        }
      ];
      sam = {
        profile = profile // {
          hostname = devEnvironment.hostName;
          roles = [ "base" ];
          pi = false;
          nativeOtel = false;
        };
        inherit (config.sam) userConfig;
        herdr = {
          worker.enable = true;
          trustedDirs = map (d: "${home}/${d}") [
            "claude-code-skills"
            "knowledge"
            "nixos-config"
            ".cache/wt"
          ];
        };
      };

      environment.systemPackages = [
        pkgs.time
        pkgs.bc
      ];
      networking.firewall.enable = false;
      programs = {
        ssh.extraConfig = "ServerAliveInterval 15\nServerAliveCountMax 200\n";
        gnupg.agent.enable = lib.mkForce false;
        dconf.enable = lib.mkForce false;
      };
      home-manager.users.${user} = {
        systemd.user = {
          services.herdr.Install.WantedBy = lib.mkForce [ ];
          timers.repo-sweep.Install.WantedBy = lib.mkForce [ ];
          timers.nixos-config-flake-update.Install.WantedBy = lib.mkForce [ ];
        };
        programs.claude-code.settings.permissions.deny = lib.mkForce [ ];
        programs.claude-code.settings.hooks.PreToolUse = [
          {
            matcher = "Bash";
            hooks = [
              {
                type = "command";
                command = lib.getExe noVerifyGuard;
                timeout = 15;
              }
            ];
          }
        ];
      };

      systemd.tmpfiles.rules = [
        "d ${home}/.ssh 0700 ${user} users -"
        "d ${home}/.config 0700 ${user} users -"
        "f ${home}/ENV-FEEDBACK.md 0644 ${user} users -"
      ]
      ++ lib.optionals (bound "gh-hosts.yml") [
        "d ${home}/.config/gh 0700 ${user} users -"
        "L+ ${home}/.config/gh/hosts.yml - - - - ${creds}/gh-hosts.yml"
      ];
    };

  instanceModule = { config, ... }: {
    options = {
      egress.github = {
        repos = mkOption {
          type = types.listOf (types.strMatching "[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+");
          default = [ ];
          example = [ "sammasak/nixos-config" ];
          description = "Repositories (owner/repo) the instance reaches through the host's proxy, git and REST; non-empty, the guest holds no GitHub credential.";
        };
        graphql = mkOption {
          type = types.bool;
          default = false;
          description = "Also pass GitHub's GraphQL API, which no repository list can bound; most gh pr and issue commands need it.";
        };
        ownRefs = mkOption {
          type = types.nullOr types.str;
          default = null;
          example = "/run/agents/agent1/manifest.json";
          description = "A host file whose JSON `.task.id` names the instance's task: its git pushes then update only `refs/heads/pool/<id>` and `refs/pool-wip/<id>` (pkgs/exec-pool-push-filter), and with no such file none. Null, a push may update any ref of a listed repository.";
        };
      };
    };
    config.credentials = lib.mkIf (onGithub config) (
      lib.remove "gh-hosts.yml" (lib.attrNames dev.credentials)
    );
  };
in
{
  imports = [
    ../core/work-locks.nix
    ./core.nix
  ];

  options.services.devEnvironments.instances = mkOption {
    type = types.attrsOf (types.submodule instanceModule);
  };

  options.sam.workers = {
    ghHostsFile = mkOption {
      type = types.nullOr types.externalPath;
      default = null;
      description = "The host user's gh `hosts.yml`, bound read-only; null when the host user has no gh login.";
    };
    ntfyUrl = mkOption {
      type = types.nullOr types.str;
      default = null;
      description = "ntfy topic URL that hears of a failed environment or egress proxy, a kernel kill in the instances' slice and a low disk; null, no alerts.";
    };
    guestModules = mkOption {
      type = types.listOf types.deferredModule;
      default = [ ];
      internal = true;
      description = "Home Manager wiring the fleet's hosts get (flake-modules/nixos-configurations.nix), reused in every worker.";
    };
  };

  config = {
    services.devEnvironments = {
      inherit user;
      uid = lib.mkIf (config.users.users.${user}.uid == null) 1000;
      shell = "fish";
      unitPrefix = "worker";
      stateDir = "/var/lib/workers";
      guestModules = [ fleetGuest ];
      sharedLocks = workLocks;
      nameservers = [ config.sam.fleet.hosts.${dnsHost}.address ];
      credentials = lib.optionalAttrs (cfg.ghHostsFile != null) { "gh-hosts.yml" = cfg.ghHostsFile; };
      alert = lib.mkIf (cfg.ntfyUrl != null) (
        pkgs.writeShellScript "dev-env-alert" ''
          ${pkgs.curl}/bin/curl -fsS -m 10 -H "Title: Environment host" -H "Priority: high" -H "Tags: warning" -d "$1" ${lib.escapeShellArg cfg.ntfyUrl}
        ''
      );
      egressInaccessible = [ "/run/secrets.d" ];
      egressSites = lib.optionalString (refsHeld != [ ]) ''
        http:// {
          bind unix/${pushSocket}
          log github-push
          ${oddMatcher}
          @push {
            path_regexp ^/${heldRepos}(\.git)?/git-receive-pack$
            method POST
          }
          @pulls {
            path_regexp ^/repos/${heldRepos}/pulls/?$
            method POST
          }
          @graphql {
            path /graphql
            method POST
          }
          @issues {
            path_regexp (?i)${issuesPath heldRepos}
            method POST PATCH
          }
          handle @odd {
            respond 403
          }
          handle @push {
            ${upstream "https://github.com" "Basic {file.${githubToken}.basic}"}
          }
          handle @pulls {
            ${upstream "https://api.github.com" "token {file.${githubToken}}"}
          }
          handle @graphql {
            ${upstream "https://api.github.com" "bearer {file.${githubToken}}"}
          }
          handle @issues {
            ${upstream "https://api.github.com" "token {file.${githubToken}}"}
          }
          handle {
            respond 403
          }
        }
      '';
      egress = {
        anthropic = {
          for = i: i.agent == "claude" || headless "claude" i;
          site = _: ''
            ${refuseOddPath}
            @other not path_regexp ^/v1/
            respond @other 403
            reverse_proxy https://api.anthropic.com {
              header_up Host {upstream_hostport}
              header_up Authorization "Bearer {file.${dev.paths.egress.credentials}/claude_oauth_token}"
              header_up -X-Api-Key
              flush_interval -1
            }
          '';
          port = 4100;
          secrets.claude_oauth_token =
            if config.sam.hostSecrets.enable && config.sops.secrets ? claude_oauth_token then
              config.sops.secrets.claude_oauth_token.path
            else
              null;
          missing = "sam.workers: a claude instance's calls are signed with the host's sops secret claude_oauth_token (sam.hostSecrets.enable), which this host does not declare.";
          guest.env = {
            ANTHROPIC_BASE_URL = "http://127.0.0.1:${toString dev.egress.anthropic.port}";
            CLAUDE_CODE_OAUTH_TOKEN = "held-by-the-host";
            CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = "1";
            CLAUDE_CODE_EVEN_MORE_DANGEROUSLY_SKIP_PERMISSIONS = "1";
          };
        };
        github = {
          for = onGithub;
          site = githubSite;
          port = 4102;
          secrets."gh-hosts.yml" = cfg.ghHostsFile;
          missing = "sam.workers: an instance with egress.github.repos is signed with the token in sam.workers.ghHostsFile, which this host does not set.";
          prepare = [ (lib.getExe githubTokenFromHosts) ];
          guest.env = {
            GH_TOKEN = "held-by-the-host";
            GH_CONFIG_DIR = "${home}/.config/gh";
          };
          guest.config = {
            programs.git = {
              enable = true;
              config.url = githubRewrite;
            };
            home-manager.users.${user} = {
              programs.git.settings.url = lib.mkForce githubRewrite;
              xdg.configFile."gh/config.yml".text = "http_unix_socket: ${dev.egress.github.socket}\n";
            };
          };
        };
      };
    };

    networking.firewall.interfaces = lib.mkIf guestsResolveHere {
      ${dnsVeth.interface}.${if dnsVeth.proto == "udp" then "allowedUDPPorts" else "allowedTCPPorts"} = [
        dnsVeth.port
      ];
    };

    services.prometheus.exporters.node.extraFlags = lib.mkIf (refsHeld != [ ]) [
      "--collector.textfile.directory=${filterMetrics}"
    ];

    systemd = lib.mkMerge [
      (lib.mkIf (refsHeld != [ ]) {
        tmpfiles.rules = [ "d ${filterMetrics} 0755 ${user} users -" ];
        services.exec-pool-push-filter = {
          description = "Holds the instances' git pushes to their own task's refs";
          wantedBy = [ "multi-user.target" ];
          before = [ "dev-env-egress.service" ];
          after = [ "systemd-tmpfiles-resetup.service" ];
          onFailure = lib.optional (dev.alert != null) "dev-env-alert@%n.service";
          serviceConfig = {
            ExecStart = "${
              lib.getExe (pkgs.callPackage ../../pkgs/exec-pool-push-filter/package.nix { })
            } ${filterSocket} ${pushSocket} ${
              pkgs.writeText "exec-pool-push-filter-slots.json" (
                builtins.toJSON (
                  lib.listToAttrs (
                    map (
                      i:
                      lib.nameValuePair i.name {
                        manifest = i.egress.github.ownRefs;
                        inherit (i.egress.github) repos;
                      }
                    ) refsHeld
                  )
                )
              )
            } ${filterMetrics}/push-filter.prom";
            User = user;
            RuntimeDirectory = baseNameOf (dirOf filterSocket);
            ReadWritePaths = [ "-${filterMetrics}" ];
            Restart = "always";
            RestartSec = 2;
            PrivateNetwork = true;
            RestrictAddressFamilies = [ "AF_UNIX" ];
            InaccessiblePaths = dev.egressInaccessible ++ [ dev.stateDir ];
            PrivateTmp = true;
            PrivateDevices = true;
            ProtectHome = true;
            ProtectSystem = "strict";
            ProtectProc = "invisible";
            ProtectKernelTunables = true;
            ProtectControlGroups = true;
            NoNewPrivileges = true;
            CapabilityBoundingSet = "";
            RestrictNamespaces = true;
            SystemCallFilter = [ "@system-service" ];
            MemoryMax = "128M";
          };
        };
      })
      (lib.mkIf (lib.any onGithub (lib.attrValues dev.instances)) {
        services.dev-env-egress-gh = {
          serviceConfig.Type = "oneshot";
          enableStrictShellChecks = true;
          script = "${config.systemd.package}/bin/systemctl try-restart dev-env-egress.service";
        };
        paths.dev-env-egress-gh = {
          wantedBy = [ "multi-user.target" ];
          pathConfig.PathChanged = cfg.ghHostsFile;
        };
      })
    ];

    sops.secrets = lib.mkIf (
      lib.any dev.egress.anthropic.for (lib.attrValues dev.instances) && config.sam.hostSecrets.enable
    ) { claude_oauth_token.restartUnits = [ "dev-env-egress.service" ]; };

    assertions = [
      {
        assertion =
          config.sam.herdr.machines != [ ] -> sameHosts (map (m: m.target) config.sam.herdr.machines);
        message = "sam.herdr.machines targets ${
          toString (map (m: m.target) config.sam.herdr.machines)
        }, not the runtime hosts of flake-modules/hosts.nix (${toString runtimeHosts}): add or drop the machine.";
      }
      {
        assertion = dev.jumpHosts != { } -> sameHosts (lib.attrValues dev.jumpHosts);
        message = "services.devEnvironments.jumpHosts names ${toString (lib.attrValues dev.jumpHosts)}, not the runtime hosts of flake-modules/hosts.nix (${toString runtimeHosts}): add or drop the jump host.";
      }
      {
        assertion = guestsResolveHere -> config.networking.firewall.backend == "iptables";
        message = "sam.workers: ${hostName} is its own guests' resolver and opens ${toString dnsVeth.port}/${dnsVeth.proto} on `${dnsVeth.interface}`, which only the iptables networking.firewall.backend reads as every veth, not ${config.networking.firewall.backend}: set the interface of the ${hostName} port ${toString dnsVeth.port} interface entry of sam.fleet.public (modules/core/fleet.nix) to the pattern this backend matches every guest veth by; modules/workers/default.nix takes it from there.";
      }
    ]
    ++ lib.optionals (dev.instances != { }) (
      lib.mapAttrsToList (n: path: {
        assertion = !reachesSshDir path;
        message = "sam.workers: services.devEnvironments.credentials.${n} (${path}) is in or above the host user's ~/.ssh, whose keys no instance gets, or has a `..` segment; GitHub goes through egress.github.";
      }) dev.credentials
      ++ [
        {
          assertion = lib.all (i: !onGithub i || !lib.elem "gh-hosts.yml" i.credentials) (
            lib.attrValues dev.instances
          );
          message = "sam.workers: an instance with egress.github.repos gets no gh-hosts.yml.";
        }
        {
          assertion = lib.all (i: !(ownRefs i && i.egress.github.graphql)) (lib.attrValues dev.instances);
          message = "sam.workers: an instance with egress.github.ownRefs opens its pull requests over REST, which the push filter reads; GraphQL's createPullRequest it cannot hold to the task.";
        }
        {
          assertion = lib.all onGithub refsHeld;
          message = "sam.workers: an instance with egress.github.ownRefs pushes through the GitHub proxy, which it reaches only with egress.github.repos.";
        }
      ]
      ++ lib.mapAttrsToList (
        n: _:
        let
          b = config.containers.${n}.bindMounts.${workLocks} or { };
          made = config.systemd.tmpfiles.settings.work-locks or { };
          dir = toString (b.hostPath or "");
        in
        {
          assertion =
            (b.isReadOnly or false)
            && lib.elem (b.mountPoint or null) [
              workLocks
              "${workLocks}:idmap"
            ]
            && (made.${dir} or { }) ? d
            && lib.all (lane: (made."${dir}/${lane}.lock" or { }) ? f) [
              "heavy-work"
              "light-work"
            ];
          message = "services.devEnvironments.instances.${n}: ${workLocks} must be bound read-only at ${workLocks} from the directory modules/core/work-locks.nix creates with its heavy-work and light-work lock files, or the guest's heavy jobs and the host's take different locks.";
        }
      ) (lib.filterAttrs (_: w: !w.paused) dev.instances)
    );
  };
}
