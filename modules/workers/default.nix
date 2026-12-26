skillsSrc:
{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  cfg = config.sam.workers;
  workLocks = "/run/work-locks";
  dev = config.services.devEnvironments;
  profile = config.sam.profile;
  user = profile.username;
  inherit (dev.paths) home;
  onGithub = i: i.egress.github.repos != [ ];
  sopsSigned = cfg.ghTokenFile != null;
  signed = sopsSigned || cfg.ghHostsFile != null;
  ghFleet = config.sam.fleet.listeners.github-egress;
  hostName = config.networking.hostName;
  forwarded = !signed && lib.elem hostName ghFleet.from;
  servesFleet = signed && ghFleet.host == hostName;
  fleetAddresses =
    h: [ config.sam.fleet.hosts.${h}.address ] ++ config.sam.fleet.hosts.${h}.extraAddresses;
  fleetSlots = map (h: {
    name = h;
    fleet = true;
    egress.github = { inherit (cfg) repos; };
  }) (lib.optionals servesFleet ghFleet.from);
  slotId = i: i.slot or "${hostName}-${i.name}";
  refsHeld = lib.optionals signed (lib.filter onGithub (lib.attrValues dev.instances) ++ fleetSlots);
  slotNames = map (n: "dev${toString n}") (lib.range 1 cfg.slots);
  shells = lib.attrNames (lib.filterAttrs (_: i: i.shell) dev.instances);
  heldRepos = repoRegex (lib.unique (lib.concatMap (i: i.egress.github.repos) refsHeld));
  filterSocket = "/run/exec-pool-push-filter/filter.sock";
  filterMetrics = "/run/exec-pool-push-filter-metrics";
  pushSocket = "/run/dev-env-egress-push/push.sock";
  egressUser = "dev-env-egress";
  repoRegex = repos: "(?i:${lib.concatMapStringsSep "|" lib.escapeRegex repos})";
  filterRoute =
    i:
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
          header_up X-Pool-Slot ${slotId i}
          flush_interval -1
        }
      }
      handle @pulls {
        reverse_proxy unix/${filterSocket} {
          header_up X-Pool-Slot ${slotId i}
        }
      }
      @pullEdit {
        path_regexp (?i)${pullPath (repoRegex i.egress.github.repos)}
        method PATCH
      }
      handle @otherPulls {
        respond 403
      }
      handle @pullEdit {
        reverse_proxy unix/${filterSocket} {
          header_up X-Pool-Slot ${slotId i}
        }
      }
      ${graphqlRoute}
      ${issuesRoute (repoRegex i.egress.github.repos) (slotId i)}
    '';
  pullPath = repos: "^/repos/${repos}/pulls/[0-9]+/?$";
  issuesPath = repos: "^/repos/${repos}/issues(/[0-9]+(/(labels|comments|assignees))?)?/?$";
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
      ${''
        reverse_proxy unix/${filterSocket} {
          header_up X-Pool-Slot ${slot}
        }
      ''}
    }
  '';
  graphqlRoute = ''
    handle /graphql {
      respond 403
    }
  '';
  githubToken = "${dev.paths.egress.private}/github-token";
  githubSecrets = lib.genAttrs [ "token" "basic" ] (key: "github_egress_${key}");
  githubAuth =
    if sopsSigned then
      lib.mapAttrs (_: n: "${dev.paths.egress.credentials}/${n}") githubSecrets
    else
      {
        token = githubToken;
        basic = "${githubToken}.basic";
      };
  githubRewrite = hostAddress: {
    "http://${hostAddress}:${toString dev.egress.github.port}/".insteadOf = [
      "https://github.com/"
      "git@github.com:"
      "ssh://git@github.com/"
    ];
  };
  ghSocket = "/run/github-egress.sock";
  dnsLan =
    lib.findFirst (p: p.port == 53 && p.lan && p.host != null)
      (throw "sam.workers: no lan port-53 entry with a host in sam.fleet.public")
      config.sam.fleet.public;
  dnsHost = dnsLan.host;
  oddMatcher = "@odd vars_regexp {http.request.orig_uri} (?i)%(2f|5c|2e|25)|(^|/)\\.\\.?(/|\\?|$)|//|\\\\";
  githubSite =
    i:
    let
      repos = repoRegex i.egress.github.repos;
    in
    ''
      # what Caddy matches is the decoded path, what GitHub gets is the raw one: refuse anything they could read apart
      ${oddMatcher}
      request_header -X-HTTP-Method-Override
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
      }
      ${lib.optionalString (i.egress.github.gitOnly or false) ''
        @rest path_regexp (?i)^/repos/
        handle @rest {
          respond 403
        }
      ''}
      ${filterRoute i}
      @git {
        path_regexp ^/${repos}(\.git)?/(info/refs|git-upload-pack|git-receive-pack)$
        method GET POST
      }
      @read {
        path_regexp ^/repos/${repos}(/.*)?$
        method GET HEAD
      }
      # every write an agent makes to a repository goes through the filter above, its issue comments and assignments
      # too. Editing a comment, review comments and reviewer requests stay off, as do merges, refs, contents, workflows,
      # releases, the repository's labels, reviews (an approval would be the owner's) and the rest.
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
        ${upstream "https://github.com" "Basic {file.${githubAuth.basic}}"}
      }
      handle @publicRefs {
        ${unsigned}
      }
      handle @publicPack {
        ${unsigned}
      }
      handle @read {
        ${upstream "https://api.github.com" "token {file.${githubAuth.token}}"}
      }

      handle {
        respond 403
      }
    '';
  forwardSite = i: ''
    ${oddMatcher}
    handle @odd {
      respond 403
    }
    handle {
      reverse_proxy ${ghFleet.url} {
        header_up -Authorization
        header_up -Cookie
        header_up X-Pool-Slot ${slotId i}
        flush_interval -1
      }
    }
  '';
  fleetSite = ''
    http://:${toString ghFleet.port} {
      log github-fleet
      @outside not remote_ip ${toString (lib.concatMap fleetAddresses ghFleet.from)}
      handle @outside {
        respond 403
      }
      @unnamed {
        ${lib.concatMapStrings (h: ''
          not {
            remote_ip ${toString (fleetAddresses h)}
            header_regexp X-Pool-Slot ^${lib.escapeRegex h}-dev[1-9][0-9]{0,2}$
          }
        '') ghFleet.from}
      }
      handle @unnamed {
        respond 403
      }
      ${githubSite {
        name = "fleet";
        slot = "{http.request.header.X-Pool-Slot}";
        egress.github = { inherit (cfg) repos; };
      }}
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
  codexKey = ../../secrets/codex/api-key.yaml;
  egressKey = ../../secrets/github/egress.yaml;
  runtimeHosts = lib.sort lib.lessThan (
    lib.mapAttrsToList (name: h: h.hostDir or name) (
      lib.filterAttrs (
        _: h: lib.elem "runtime-host" h.roles
      ) config._module.args.hostsTable.configurations.nixos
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
      ]
      ++ cfg.guestModules;

      _module.args.pkgs = lib.mkForce pkgs;
      assertions = [
        {
          assertion = os.config.nixpkgs.overlays == [ ];
          message = "A worker guest shares the host's nixpkgs instance, so its nixpkgs.overlays are ignored: put overlays on the host (modules/workers/default.nix).";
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
          trustedDirs =
            map (d: "${home}/${d}") [
              "claude-code-skills"
              "knowledge"
              "nixos-config"
              ".cache/wt"
              "work"
            ]
            ++ [ "/tmp" ];
        };
      };

      environment.systemPackages = [
        pkgs.time
        pkgs.bc
        (pkgs.callPackage ../../pkgs/worker-start/package.nix {
          prompts = "${skillsSrc}/skills/factory-loop/prompts";
        })
        (pkgs.callPackage ../../pkgs/guest-probe/package.nix { })
      ];
      environment.etc."guest-probe.json".text = builtins.toJSON {
        host = devEnvironment.hostAddress;
        github_port = dev.egress.github.port;
        inherit (cfg) repos;
        gateway = [ config.sam.fleet.gateway ];
        lan = lib.mapAttrsToList (_: h: h.address) (
          lib.filterAttrs (_: h: h.power == null && !h.sleeps) config.sam.fleet.hosts
        );
        public = [
          "1.1.1.1"
          "140.82.121.4"
        ];
      };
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
        };
        programs.claude-code.settings = {
          permissions.deny = lib.mkForce [ "AskUserQuestion" ];
          permissions.defaultMode = "bypassPermissions";
          skipDangerousModePermissionPrompt = true;
          enableAllProjectMcpServers = true;
          theme = "dark";
          env = {
            DISABLE_UPDATES = "1";
            DISABLE_ERROR_REPORTING = "1";
            CLAUDE_CODE_DISABLE_FEEDBACK_SURVEY = "1";
          };
        };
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
      ];
    };

  instanceModule = {
    options = {
      egress.github = {
        gitOnly = lib.mkEnableOption "Git transport only, denying GitHub REST access for this guest";
        repos = mkOption {
          type = types.listOf (types.strMatching "[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+");
          default = [ ];
          example = [ "sammasak/nixos-config" ];
          description = "Repositories (owner/repo) the instance reaches through the host's proxy, git and REST, signed with the token of sam.workers.ghTokenFile or, without it, ghHostsFile; its pushes create or move only `refs/heads/pool/*` branches (pkgs/exec-pool-push-filter). Any other repository is a git fetch alone, unsigned, so only a public one answers. On a host with neither that calls sam.fleet.listeners.github-egress the list is unused: every call goes to that listener, whose host holds it to its own sam.workers.repos and push filter, as a slot named after the calling host.";
        };
      };
      shell = mkOption {
        type = types.bool;
        default = false;
        description = "Whether the host user may `machinectl shell` into the instance as that user (polkit), as a Herdr pane does.";
      };
    };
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
    slots = mkOption {
      type = types.ints.unsigned;
      default = 0;
      description = "How many interactive claude instances dev1..devN the host declares, each with a 2G reserve, egress.github.repos from sam.workers.repos and a shell for the host user.";
    };
    repos = mkOption {
      type = types.listOf types.str;
      default = map (r: "sammasak/${r}") [
        "nixos-config"
        "skills"
        "factum"
        "nix-audit"
        "llm-gateway"
        "rf-proto"
        "herman"
        "devenv-platform"
        "paddock"
        "pi-harness"
      ];
      description = "The fleet's GitHub repositories, OWNER/REPO, a worker fetches from and pushes its pool/<id> branch to.";
    };
    ghHostsFile = mkOption {
      type = types.nullOr types.externalPath;
      default = null;
      description = "The host user's gh `hosts.yml`, whose token the proxy signs egress.github calls with while ghTokenFile is null; null when the host user has no gh login.";
    };
    ghTokenFile = mkOption {
      type = types.nullOr types.path;
      default = if builtins.pathExists egressKey then egressKey else null;
      defaultText = lib.literalExpression "secrets/github/egress.yaml once it exists, else null";
      description = "The sops file whose `token`, and `basic` (base64 of `x-access-token:` and that token), the proxy signs egress.github calls with, as credentials of its own unit; null, the token of ghHostsFile signs them.";
    };
    ntfyUrl = mkOption {
      type = types.nullOr types.str;
      default = null;
      description = "ntfy topic URL that hears of a failed environment or egress proxy, a kernel kill in the instances' slice and a low disk; null, no alerts.";
    };
    codexKeyFile = mkOption {
      type = types.nullOr types.path;
      default = if builtins.pathExists codexKey then codexKey else null;
      defaultText = lib.literalExpression "secrets/codex/api-key.yaml once it exists, else null";
      description = "The sops file whose codex_api_key, an OpenAI API key, the host's openai egress site signs its claude instances' Codex calls with; null, no instance gets the site.";
    };
    egressPagesOwner = lib.mkEnableOption "publishing to the homelab-owner topic through this host's ntfy egress, which only the coordinator's host (lenovo) may do";
    guestModules = mkOption {
      type = types.listOf types.deferredModule;
      default = [ ];
      internal = true;
      description = "Home Manager wiring the fleet's hosts get (flake-modules/nixos-configurations.nix), reused in every worker.";
    };
  };

  config = {
    _module.args.hostsTable = lib.mkDefault (import ../../flake-modules/hosts.nix);
    services.devEnvironments = {
      inherit user;
      instances = lib.genAttrs slotNames (_: {
        headlessAgents = [ "claude" ];
        egress.github = { inherit (cfg) repos; };
        memory.reserved = "2G";
        shell = true;
      });
      hostEgress = lib.mkIf config.sam.profile.devTools [ "ntfy" ];
      uid = lib.mkIf (config.users.users.${user}.uid == null) 1000;
      stateDir = "/var/lib/workers";
      guestModules = [ fleetGuest ];
      sharedLocks = workLocks;
      nameservers = [ config.sam.fleet.hosts.${dnsHost}.address ];
      alert = lib.mkIf (cfg.ntfyUrl != null) (
        pkgs.writeShellScript "dev-env-alert" ''
          ${pkgs.curl}/bin/curl -fsS -m 10 -H "Title: Environment host" -H "Priority: high" -H "Tags: warning" -H @"$CREDENTIALS_DIRECTORY/ntfy-auth" -d "$1" ${lib.escapeShellArg cfg.ntfyUrl}
        ''
      );
      egressSites =
        lib.optionalString (refsHeld != [ ]) ''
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
            @pullEdit {
              path_regexp (?i)${pullPath heldRepos}
              method PATCH
            }
            @issues {
              path_regexp (?i)${issuesPath heldRepos}
              method POST PATCH
            }
            handle @odd {
              respond 403
            }
            handle @push {
              ${upstream "https://github.com" "Basic {file.${githubAuth.basic}}"}
            }
            handle @pulls {
              ${upstream "https://api.github.com" "token {file.${githubAuth.token}}"}
            }
            handle @pullEdit {
              ${upstream "https://api.github.com" "token {file.${githubAuth.token}}"}
            }
            handle @issues {
              ${upstream "https://api.github.com" "token {file.${githubAuth.token}}"}
            }
            handle {
              respond 403
            }
          }
        ''
        + lib.optionalString servesFleet fleetSite;
      egress = {
        anthropic = {
          for = headless "claude";
          site = w: ''
            ${refuseOddPath}
            @other {
              not path_regexp ^/v1/
              ${lib.optionalString (w.name == "host") ''
                not {
                  method GET
                  path_regexp ^/api/oauth/usage$
                }
              ''}
            }
            respond @other 403
            reverse_proxy https://api.anthropic.com {
              header_up Host {upstream_hostport}
              header_up Authorization "Bearer {file.${dev.paths.egress.credentials}/claude_oauth_token}"
              header_up -X-Api-Key
              flush_interval -1
            }
          '';
          port = 4100;
          secrets.claude_oauth_token = config.sops.secrets.claude_oauth_token.path or null;
          missing = "sam.workers: a claude instance's calls are signed with the host's sops secret claude_oauth_token, which this host does not declare.";
          guest.config =
            { devEnvironment, ... }:
            {
              environment.variables.ANTHROPIC_BASE_URL = "http://${devEnvironment.hostAddress}:${toString dev.egress.anthropic.port}";
            };
          guest.env = {
            CLAUDE_CODE_OAUTH_TOKEN = "held-by-the-host";
            CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC = "1";
            CLAUDE_CODE_EVEN_MORE_DANGEROUSLY_SKIP_PERMISSIONS = "1";
            CLAUDE_CODE_DISABLE_MOUNTED_DRIVE_RM_PROMPT = "1";
            CLAUDE_CODE_DISABLE_INLINE_SHELL_RM_PROMPT = "1";
            CLAUDE_CODE_DISABLE_SUBSTITUTION_RM_PROMPT = "1";
            CLAUDE_CODE_DISABLE_DANGEROUS_RM_TIMEOUT = "1";
          };
        };
        openai = {
          for = i: cfg.codexKeyFile != null && headless "claude" i;
          site = _: ''
            ${refuseOddPath}
            @other not path_regexp ^/v1/(responses|models)(/|$)
            respond @other 403
            reverse_proxy https://api.openai.com {
              header_up Host {upstream_hostport}
              header_up Authorization "Bearer {file.${dev.paths.egress.credentials}/codex_api_key}"
              header_up -Cookie
              header_up -OpenAI-Organization
              header_up -OpenAI-Project
              flush_interval -1
            }
          '';
          port = 4116;
          secrets.codex_api_key = config.sops.secrets.codex_api_key.path or null;
          missing = "sam.workers: a guest's Codex calls are signed with the host's sops secret codex_api_key (sam.workers.codexKeyFile), which this host does not declare.";
          guest.config =
            { devEnvironment, ... }:
            {
              home-manager.users.${user}.home.file.".codex/config.toml".text = lib.mkBefore ''
                model_provider = "host"
                model_providers.host = { name = "the host's openai egress", base_url = "http://${devEnvironment.hostAddress}:${toString dev.egress.openai.port}/v1", env_key = "CODEX_API_KEY" }
              '';
            };
          guest.env.CODEX_API_KEY = "held-by-the-host";
        };
        gateway = {
          for = headless "pi";
          site = _: ''
            ${refuseOddPath}
            @other not path_regexp ^/v1/
            respond @other 403
            reverse_proxy ${config.sam.fleet.listeners.gateway-api.url} {
              header_up Host {upstream_hostport}
              header_up Authorization "Bearer {file.${dev.paths.egress.credentials}/llm_gateway_pi_key}"
              header_up -Cookie
              flush_interval -1
            }
          '';
          port = 4110;
          secrets.llm_gateway_pi_key = config.sops.secrets.llm_gateway_pi_key.path or null;
          missing = "sam.workers: a pi instance's gateway calls are signed with the host's sops secret llm_gateway_pi_key (sam.profile.pi), which this host does not declare.";
          guest.env = {
            PI_SKIP_VERSION_CHECK = "1";
            PI_TELEMETRY = "0";
            PICODE_MAX_TASK_CHARS = "0";
          };
          guest.config =
            { devEnvironment, ... }:
            {
              sam.profile.pi = lib.mkForce true;
              home-manager.users.${user}.sam.pi = {
                gatewayUrl = "http://${devEnvironment.hostAddress}:${toString dev.egress.gateway.port}";
                apiKey = "held-by-the-host";
              };
            };
        };
        otel = {
          for = i: profile.nativeOtel && headless "claude" i;
          site = w: ''
            ${refuseOddPath}
            @other {
              not {
                method POST
                path_regexp ^/v1/(metrics|logs)$
              }
            }
            respond @other 403
            reverse_proxy ${config.sam.claude.telemetry.endpoint} {
              header_up X-Otel-Worker ${w.name}
            }
          '';
          port = 4117;
          missing = "";
          guest.config =
            { devEnvironment, ... }:
            {
              sam.claude.telemetry = {
                enable = true;
                endpoint = "http://${devEnvironment.hostAddress}:${toString dev.egress.otel.port}";
                resourceAttributes."host.name" = lib.toLower profile.hostname;
              };
            };
        };
        ntfy = {
          for = _: false;
          site = _: ''
            ${refuseOddPath}
            @publish {
              method POST PUT
              path_regexp ^/(${
                lib.concatStringsSep "|" (
                  lib.filter (t: cfg.egressPagesOwner || t != "homelab-owner") (import ../homelab/ntfy-topics.nix)
                )
              })$
            }
            handle @publish {
              reverse_proxy ${config.sam.fleet.ntfy.url} {
                header_up Host {upstream_hostport}
                header_up Authorization "Bearer {file.${dev.paths.egress.credentials}/ntfy_publish_token}"
                header_up -Cookie
              }
            }
            respond 403
          '';
          port = 4112;
          secrets.ntfy_publish_token = config.sops.secrets."ntfy/publish_token".path or null;
          missing = "sam.workers: the host's ntfy site signs with the sops secret ntfy/publish_token (modules/homelab/failure-pages.nix), which this host does not declare.";
        };
        github = {
          for = onGithub;
          site = if signed then githubSite else forwardSite;
          port = 4102;
          secrets =
            if sopsSigned then
              lib.mapAttrs' (_: n: lib.nameValuePair n (config.sops.secrets.${n}.path or null)) githubSecrets
            else
              lib.optionalAttrs (!forwarded) { "gh-hosts.yml" = cfg.ghHostsFile; };
          missing = "sam.workers: an instance with egress.github.repos is signed with the token in sam.workers.ghTokenFile or ghHostsFile, neither of which this host sets, and the host does not call sam.fleet.listeners.github-egress.";
          prepare = lib.optional (signed && !sopsSigned) (lib.getExe githubTokenFromHosts);
          guest.env = {
            GH_TOKEN = "held-by-the-host";
            GH_CONFIG_DIR = "${home}/.config/gh";
          };
          guest.config =
            { config, devEnvironment, ... }:
            {
              programs.git = {
                enable = true;
                config.url = githubRewrite devEnvironment.hostAddress;
              };
              home-manager.users.${user} = {
                programs.git.settings.url = lib.mkForce (githubRewrite devEnvironment.hostAddress);
                xdg.configFile."gh/config.yml".text = "http_unix_socket: ${ghSocket}\n";
              };
              systemd.sockets.github-egress = {
                wantedBy = [ "sockets.target" ];
                listenStreams = [ ghSocket ];
                socketConfig = {
                  SocketUser = user;
                  SocketMode = "0600";
                };
              };
              systemd.services.github-egress.serviceConfig = {
                User = user;
                ExecStart = "${config.systemd.package}/lib/systemd/systemd-socket-proxyd ${devEnvironment.hostAddress}:${toString dev.egress.github.port}";
              };
            };
        };
      };
    };

    security.polkit.extraConfig = lib.mkIf (shells != [ ]) ''
      polkit.addRule(function(action, subject) {
        if (action.id == "org.freedesktop.machine1.shell" && subject.user == "${user}"
            && ${builtins.toJSON shells}.indexOf(action.lookup("machine")) >= 0
            && action.lookup("user") == "${user}") {
          return polkit.Result.YES;
        }
      });
    '';

    services.prometheus.exporters.node.extraFlags = lib.mkIf (refsHeld != [ ]) [
      "--collector.textfile.directory=${filterMetrics}"
    ];

    systemd = lib.mkMerge [
      (lib.mkIf ((dev.instances != { } || dev.hostEgress != [ ]) && cfg.ntfyUrl != null) {
        services."dev-env-alert@".serviceConfig.LoadCredential = [
          "ntfy-auth:${config.sops.templates."ntfy-publish.header".path}"
        ];
      })
      (lib.mkIf (refsHeld != [ ]) {
        services.dev-env-egress.serviceConfig = {
          RuntimeDirectory = baseNameOf (dirOf pushSocket);
          User = egressUser;
        };
        services.exec-pool-push-filter = {
          description = "Holds the instances' git pushes to refs/heads/pool/ branches";
          wantedBy = [ "multi-user.target" ];
          before = [ "dev-env-egress.service" ];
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
                      lib.nameValuePair (if i.fleet or false then i.name else slotId i) (
                        { inherit (i.egress.github) repos; } // lib.optionalAttrs (i.fleet or false) { fleet = true; }
                      )
                    ) refsHeld
                  )
                )
              )
            } ${filterMetrics}/push-filter.prom";
            DynamicUser = true;
            User = egressUser;
            RuntimeDirectory = [
              (baseNameOf (dirOf filterSocket))
              (baseNameOf filterMetrics)
            ];
            Restart = "always";
            RestartSec = 2;
            PrivateNetwork = true;
            RestrictAddressFamilies = [ "AF_UNIX" ];
            InaccessiblePaths = [
              "/run/secrets.d"
              dev.stateDir
            ];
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
      (lib.mkIf (refsHeld != [ ] && !sopsSigned) {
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

    sops.secrets = lib.mkMerge [
      (lib.mkIf (lib.elem "ntfy" dev.hostEgress) {
        "ntfy/publish_token".restartUnits = [ "dev-env-egress.service" ];
      })
      (lib.mkIf (lib.any dev.egress.anthropic.for (lib.attrValues dev.instances)) {
        claude_oauth_token = {
          sopsFile = ../../secrets/claude/oauth.yaml;
          restartUnits = [ "dev-env-egress.service" ];
        };
      })
      (lib.mkIf (lib.elem "anthropic" dev.hostEgress) {
        claude_oauth_token = {
          sopsFile = ../../secrets/claude/oauth.yaml;
          owner = lib.mkForce "root";
          restartUnits = [ "dev-env-egress.service" ];
        };
      })
      (lib.mkIf (lib.any dev.egress.openai.for (lib.attrValues dev.instances)) {
        codex_api_key = {
          sopsFile = cfg.codexKeyFile;
          restartUnits = [ "dev-env-egress.service" ];
        };
      })
      (lib.mkIf (sopsSigned && lib.any onGithub (lib.attrValues dev.instances)) (
        lib.mapAttrs' (
          key: n:
          lib.nameValuePair n {
            inherit key;
            sopsFile = cfg.ghTokenFile;
            owner = "root";
            mode = "0400";
            restartUnits = [ "dev-env-egress.service" ];
          }
        ) githubSecrets
      ))
      (lib.mkIf (lib.elem "gateway" dev.hostEgress) {
        llm_gateway_pi_key = {
          sopsFile = ../../secrets/claude/llm-gateway.yaml;
          owner = lib.mkForce "root";
          restartUnits = [ "dev-env-egress.service" ];
        };
      })
      (lib.mkIf (lib.any (headless "pi") (lib.attrValues dev.instances)) {
        llm_gateway_pi_key = {
          sopsFile = ../../secrets/claude/llm-gateway.yaml;
          restartUnits = [ "dev-env-egress.service" ];
        };
      })
    ];

    assertions = [
      {
        assertion = !sopsSigned || cfg.ghHostsFile == null;
        message = "sam.workers: ghTokenFile and ghHostsFile are both set, and GitHub calls are signed from one source: drop ghHostsFile, the sops secret replaces the home's gh login.";
      }
      {
        assertion =
          config.sam.herdr.machines != [ ] -> sameHosts (map (m: m.target) config.sam.herdr.machines);
        message = "sam.herdr.machines targets ${
          toString (map (m: m.target) config.sam.herdr.machines)
        }, not the runtime hosts of flake-modules/hosts.nix (${toString runtimeHosts}): add or drop the machine.";
      }
    ]
    ++ lib.optionals (dev.instances != { }) (
      lib.mapAttrsToList (
        n: _:
        let
          b = config.containers.${n}.bindMounts.${workLocks} or { };
          made = config.systemd.tmpfiles.settings.work-locks or { };
          dir = toString (b.hostPath or "");
        in
        {
          assertion =
            (b.isReadOnly or false)
            && (b.mountPoint or null) == "${workLocks}:idmap"
            && (made.${dir} or { }) ? d
            && lib.all (lane: (made."${dir}/${lane}.lock" or { }) ? f) [
              "heavy-work"
              "light-work"
            ];
          message = "services.devEnvironments.instances.${n}: ${workLocks} must be bound read-only at ${workLocks} from the directory modules/core/work-locks.nix creates with its heavy-work and light-work lock files, or the guest's heavy jobs and the host's take different locks.";
        }
      ) dev.instances
    );
  };
}
