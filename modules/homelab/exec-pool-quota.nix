{
  config,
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
  settings = pkgs.writeText "exec-pool-quota-policy.json" (
    builtins.toJSON {
      enabled = cfg.enable;
      inherit (cfg)
        reserveBps
        observationMaxAgeSecs
        burstAllowanceTokens
        accounts
        routes
        classes
        ;
    }
  );
  timestamp = types.strMatching "[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(\\.[0-9]+)?(Z|[+-][0-9]{2}:[0-9]{2})";
  limits = types.submodule {
    options = {
      maxTokensPerClass = mkOption { type = types.ints.positive; };
      maxTokensPerTask = mkOption { type = types.ints.positive; };
      maxTokensPerTurn = mkOption { type = types.ints.positive; };
      maxTokensPerRound = mkOption { type = types.ints.positive; };
      maxConcurrency = mkOption { type = types.ints.between 1 4294967295; };
      maxTurns = mkOption { type = types.ints.between 1 4294967295; };
      maxRounds = mkOption { type = types.ints.between 1 4294967295; };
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
        };
        provenance = mkOption { type = types.strMatching "[^[:space:]].{0,255}"; };
        allowance = mkOption {
          type = types.nullOr types.ints.positive;
          default = null;
          description = "Absolute units only. A CLI usage percentage is metadata and must never be converted into this allowance.";
        };
        resetPeriodSecs = mkOption { type = types.ints.positive; };
        resetTimezone = mkOption { type = types.strMatching "[A-Za-z0-9_+-]+(/[A-Za-z0-9_+-]+)*"; };
        validFrom = mkOption { type = timestamp; };
        resetAt = mkOption { type = timestamp; };
        observedAt = mkOption { type = timestamp; };
        usagePercent = mkOption {
          type = types.nullOr (types.ints.between 0 100);
          default = null;
        };
        exhausted = mkOption {
          type = types.bool;
          default = false;
        };
        resetConfirmed = mkOption {
          type = types.bool;
          default = false;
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
      };
      maxConcurrency = mkOption { type = types.ints.between 1 4294967295; };
    };
  };
  route = types.submodule {
    options = {
      account = mkOption { type = types.strMatching "[A-Za-z0-9][A-Za-z0-9._-]{0,63}"; };
      agent = mkOption {
        type = types.enum [
          "claude"
          "codex"
          "pi"
          "none"
        ];
      };
      model = mkOption { type = types.strMatching "[^[:space:]].{0,127}"; };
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
      lowRisk = mkOption { type = limits; };
      highRisk = mkOption { type = limits; };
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
    };
    burstAllowanceTokens = mkOption {
      type = types.ints.unsigned;
      default = 0;
      description = "Explicit token burst above linear pacing; still bounded by the reserve-adjusted account budget.";
    };
    accounts = mkOption {
      type = types.attrsOf account;
      default = { };
    };
    routes = mkOption {
      type = types.listOf route;
      default = [ ];
    };
    classes = mkOption {
      type = types.attrsOf class;
      default = { };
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
