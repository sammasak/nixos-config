{
  config,
  extendModules,
  factsCheck,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  pool = config.homelab.execPool;
  cfg = pool.quota;
  pkg = pkgs.callPackage ../../pkgs/exec-pool/package.nix { };
  runnerServices = map (slot: "exec-pool-runner-${slot}") (
    map (n: "pool${toString n}") (lib.range 1 pool.slots)
  );
  runnerUnits = map (name: "${name}.service") runnerServices;
  quotaDependency = {
    after = [ "exec-pool-quota-policy.service" ];
    requires = [ "exec-pool-quota-policy.service" ];
  };
  policyOf =
    c:
    let
      q = c.homelab.execPool.quota;
    in
    {
      enabled = q.enable;
      inherit (q)
        reserveBps
        observationMaxAgeSecs
        burstAllowanceTokens
        accounts
        routes
        classes
        ;
    };
  settings = pkgs.writeText "exec-pool-quota-policy.json" (builtins.toJSON (policyOf config));
  quotaFixture = {
    homelab.execPool.quota = {
      enable = true;
      accounts = {
        unknown-budget = {
          provider = "openai";
          budget = null;
          maxConcurrency = 3;
        };
        operator-proxy = {
          provider = "openai";
          maxConcurrency = 2;
          budget = {
            source = "operatorBudget";
            units = "tokenProxy";
            provenance = "operator estimate for review fixture";
            allowance = null;
            resetPeriodSecs = 3600;
            resetTimezone = "UTC";
            validFrom = "2026-12-03T00:00:00Z";
            resetAt = "2026-12-03T01:00:00Z";
            observedAt = "2026-12-03T00:30:00Z";
            usagePercent = 42;
            exhausted = false;
            resetConfirmed = true;
          };
        };
        native-observation = {
          provider = "openai";
          maxConcurrency = 2;
          budget = {
            source = "observationOnly";
            units = "unknown";
            provenance = "native usage percentage and reset observation";
            usagePercent = 42;
            resetPeriodSecs = 3600;
            resetTimezone = "UTC";
            validFrom = "2026-12-03T00:00:00Z";
            resetAt = "2026-12-03T01:00:00Z";
            observedAt = "2026-12-03T00:30:00Z";
            exhausted = false;
            resetConfirmed = true;
          };
        };
      };
      routes = [
        {
          account = "operator-proxy";
          agent = "codex";
          model = "gpt-6-luna";
        }
      ];
    };
    homelab.execPool.shipper.enable = true;
  };
  unit = c: name: { inherit (c.systemd.services.${name}) after requires; };
  quotaFacts = {
    default =
      let
        s = config.systemd.services.exec-pool-quota-policy;
      in
      {
        policy = policyOf config;
        service = {
          inherit (s) after before requires;
          hasRestartTriggers = s.restartTriggers != [ ];
          user = s.serviceConfig.User;
          group = s.serviceConfig.Group;
          execStart = builtins.unsafeDiscardStringContext s.serviceConfig.ExecStart;
          remainAfterExit = s.serviceConfig.RemainAfterExit;
        };
        runnerRequires = (unit config "exec-pool-runner-pool1").requires;
      };
    configured =
      let
        c = (extendModules { modules = [ quotaFixture ]; }).config;
      in
      {
        policy = policyOf c;
        serviceBefore = c.systemd.services.exec-pool-quota-policy.before;
        runner = unit c "exec-pool-runner-pool1";
        shipper = unit c "exec-pool-shipper";
      };
    expectedConsumers = runnerUnits;
  };
  timestamp = types.strMatching "[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})";
  limits = types.submodule {
    options = {
      maxTokensPerClass = mkOption {
        type = types.ints.positive;
        description = "Maximum cumulative charged and reserved tokens for this risk class in one account window.";
      };
      maxTokensPerTask = mkOption {
        type = types.ints.positive;
        description = "Maximum cumulative charged and reserved tokens for one task in this risk class.";
      };
      maxTokensPerTurn = mkOption {
        type = types.ints.positive;
        description = "Maximum cumulative charged and reserved tokens for one turn in this risk class.";
      };
      maxTokensPerRound = mkOption {
        type = types.ints.positive;
        description = "Maximum cumulative charged and reserved tokens for one round in this risk class.";
      };
      maxConcurrency = mkOption {
        type = types.ints.between 1 4294967295;
        description = "Maximum simultaneous admitted tasks in this risk class for one account.";
      };
      maxTurns = mkOption {
        type = types.ints.between 1 4294967295;
        description = "Maximum number of turns admitted for one task in this risk class.";
      };
      maxRounds = mkOption {
        type = types.ints.between 1 4294967295;
        description = "Maximum number of rounds admitted for one task in this risk class.";
      };
    };
  };
  budget = types.nullOr (
    types.submodule {
      options = {
        units = mkOption {
          type = types.enum [
            "providerTokens"
            "tokenProxy"
            "unknown"
          ];
          description = "providerTokens is an actual provider allowance; tokenProxy is an explicitly estimated operator budget; unknown records observations without an allowance.";
        };
        source = mkOption {
          type = types.enum [
            "supportedAllowance"
            "operatorBudget"
            "observationOnly"
          ];
          description = "Origin of the budget record: supported provider allowance, explicit operator estimate, or observations without an allowance.";
        };
        provenance = mkOption {
          type = types.strMatching "[^[:space:]].{0,255}";
          description = "Short source or reasoning record for this budget, retained with policy history.";
        };
        allowance = mkOption {
          type = types.nullOr types.ints.positive;
          default = null;
          description = "Absolute units only. A CLI usage percentage is metadata and must never be converted into this allowance.";
        };
        resetPeriodSecs = mkOption {
          type = types.ints.positive;
          description = "Length of the provider or operator budget window in seconds.";
        };
        resetTimezone = mkOption {
          type = types.strMatching "[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*";
          description = "Timezone used to interpret the budget window and its reset.";
        };
        validFrom = mkOption {
          type = timestamp;
          description = "Start of the window for which this budget observation or allowance is valid.";
        };
        resetAt = mkOption {
          type = timestamp;
          description = "Recorded reset time for the budget window; passage of time alone does not replenish it.";
        };
        observedAt = mkOption {
          type = timestamp;
          description = "Time the allowance and usage metadata were observed.";
        };
        usagePercent = mkOption {
          type = types.nullOr (types.ints.between 0 100);
          default = null;
          description = "Provider-reported usage percentage, retained as metadata and never converted into an allowance.";
        };
        exhausted = mkOption {
          type = types.bool;
          default = false;
          description = "Whether the source explicitly reported that the budget is exhausted.";
        };
        resetConfirmed = mkOption {
          type = types.bool;
          default = false;
          description = "Whether an operator or supported source explicitly confirmed the recorded reset.";
        };
      };
    }
  );
  account = types.submodule {
    options = {
      provider = mkOption {
        type = types.strMatching "[A-Za-z0-9][A-Za-z0-9._-]{0,127}";
        description = "Explicit provider identity for this shared account; it is not inferred from a route alias.";
      };
      budget = mkOption {
        type = budget;
        default = null;
        description = "Current budget record; null or an unknown allowance keeps admission parked when enforcement is enabled.";
      };
      maxConcurrency = mkOption {
        type = types.ints.between 1 4294967295;
        description = "Maximum simultaneous admitted tasks using this shared account.";
      };
    };
  };
  route = types.submodule {
    options = {
      account = mkOption {
        type = types.strMatching "[A-Za-z0-9][A-Za-z0-9._-]{0,63}";
        description = "Configured shared-account key used for quota admission.";
      };
      agent = mkOption {
        type = types.enum [
          "claude"
          "codex"
          "pi"
          "none"
        ];
        description = "Agent identity this explicitly qualified model route permits.";
      };
      model = mkOption {
        type = types.strMatching "[^[:space:]].{0,127}";
        description = "Exact model name associated with this route; aliases are not used to infer an account.";
      };
      qualified = mkOption {
        type = types.bool;
        default = false;
        description = "Explicit qualification is required; this route never enables automatic fallback.";
      };
      maxRisk = mkOption {
        type = types.enum [
          "low"
          "high"
        ];
        default = "low";
        description = "Maximum risk explicitly qualified for this route. Unknown task risk is treated as high.";
      };
    };
  };
  class = types.submodule {
    options = {
      lowRisk = mkOption {
        type = limits;
        description = "Admission limits for tasks explicitly classified as low risk.";
      };
      highRisk = mkOption {
        type = limits;
        description = "Admission limits for high-risk and unknown-risk tasks.";
      };
    };
  };
in
{
  options.homelab.execPool.quota = {
    enable = mkOption {
      type = types.bool;
      default = false;
      description = "Enforce configured shared-account budgets at claim time. Enabled policy with any unknown budget parks admission.";
    };
    reserveBps = mkOption {
      type = types.ints.between 0 10000;
      default = 1500;
      description = "Budget fraction kept in reserve; 1500 basis points is 15 percent.";
    };
    observationMaxAgeSecs = mkOption {
      type = types.ints.positive;
      default = 3600;
      description = "Maximum age in seconds for a budget observation to be considered fresh for admission.";
    };
    burstAllowanceTokens = mkOption {
      type = types.ints.unsigned;
      default = 0;
      description = "Explicit token burst above linear pacing; still bounded by the reserve-adjusted account budget.";
    };
    accounts = mkOption {
      type = types.attrsOf account;
      default = { };
      description = "Explicit shared quota accounts and their allowance observations and concurrency limits.";
    };
    routes = mkOption {
      type = types.listOf route;
      default = [ ];
      description = "Explicit agent and model routes to shared accounts; routes are unqualified unless opted in.";
    };
    classes = mkOption {
      type = types.attrsOf class;
      default = { };
      description = "Per-class admission limits for low-risk and high-risk work.";
    };
  };

  config = lib.mkIf (pool.enable && lib.elem "queue" pool.roles) {
    assertions = [
      {
        assertion = lib.all (name: builtins.match "[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}" name != null) (
          builtins.attrNames cfg.accounts
        );
        message = "homelab.execPool.quota.accounts: account keys must be 1-64 bounded identifiers.";
      }
      {
        assertion = lib.all (name: builtins.match "[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}" name != null) (
          builtins.attrNames cfg.classes
        );
        message = "homelab.execPool.quota.classes: class keys must be 1-64 bounded identifiers.";
      }
      {
        assertion = lib.all (r: builtins.hasAttr r.account cfg.accounts) cfg.routes;
        message = "homelab.execPool.quota.routes: each route must name a configured shared account.";
      }
      {
        assertion = lib.all (
          a:
          a.budget == null
          || (
            (a.budget.source == "supportedAllowance" && a.budget.units == "providerTokens")
            || (a.budget.source == "operatorBudget" && a.budget.units == "tokenProxy")
            || (
              a.budget.source == "observationOnly" && a.budget.units == "unknown" && a.budget.allowance == null
            )
          )
        ) (builtins.attrValues cfg.accounts);
        message = "homelab.execPool.quota: supportedAllowance requires providerTokens, operatorBudget requires tokenProxy, and observationOnly requires unknown units with no allowance.";
      }
      {
        assertion = lib.all (a: a.budget == null || a.budget.resetPeriodSecs > 0) (
          builtins.attrValues cfg.accounts
        );
        message = "homelab.execPool.quota.accounts.*.budget.resetPeriodSecs: must be positive.";
      }
    ];
    sam.checks.exec-pool-quota = factsCheck pkgs "exec-pool-quota" ./test-exec-pool-quota.py quotaFacts;

    systemd.services = {
      exec-pool-quota-policy = {
        description = "Install the execution pool's declarative quota policy";
        after = [
          "postgresql.target"
          "exec-pool-migrate.service"
        ];
        requires = [ "exec-pool-migrate.service" ];
        before = runnerUnits ++ lib.optional pool.shipper.enable "exec-pool-shipper.service";
        wantedBy = [ "multi-user.target" ];
        restartTriggers = [ settings ];
        environment.EXEC_POOL_DB = "host=/run/postgresql dbname=exec_pool user=exec_pool";
        serviceConfig = {
          Type = "oneshot";
          RemainAfterExit = true;
          ExecStart = "${lib.getExe pkg} quota-policy --file ${settings} --reason 'declarative NixOS quota policy'";
          User = "exec_pool";
          Group = "exec_pool";
          MemoryMax = "32M";
          ProtectSystem = "strict";
          ProtectHome = true;
          PrivateTmp = true;
          PrivateNetwork = true;
          RestrictAddressFamilies = [ "AF_UNIX" ];
          NoNewPrivileges = true;
        };
      };
    }
    // lib.optionalAttrs cfg.enable (
      lib.genAttrs runnerServices (_: quotaDependency)
      // lib.optionalAttrs pool.shipper.enable { exec-pool-shipper = quotaDependency; }
    );
  };
}
