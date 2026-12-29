{
  config,
  lib,
  pkgs,
  ...
}:
let
  inherit (lib) mkOption types;
  models = config.homelab.assistant.models;
  python = pkgs.python3.withPackages (ps: [ (ps.toPythonModule pkgs.openWebui) ]);
  json = (pkgs.formats.json { }).type;
  preset = types.submodule {
    options = {
      name = mkOption {
        type = types.str;
        description = "The name the model picker shows; changing it renames the record in place.";
      };
      base_model_id = mkOption {
        type = types.nullOr types.str;
        default = null;
        description = "The model the preset wraps.";
      };
      params = mkOption {
        type = json;
        default = { };
        description = "Inference parameters as the workspace editor stores them, the system prompt included.";
      };
      meta = mkOption {
        type = json;
        default = { };
        description = "Non-secret metadata such as description and tags.";
      };
      access_grants = mkOption {
        type = types.listOf (types.attrsOf types.str);
        default = [ ];
        description = "Grants with principal_type, principal_id and permission; empty: admins only.";
      };
      is_active = mkOption {
        type = types.bool;
        default = true;
        description = "Whether the picker offers the preset.";
      };
      adopt = mkOption {
        type = types.bool;
        default = false;
        description = "Take over an existing record with this ID that this configuration did not create.";
      };
    };
  };
in
{
  options.homelab.assistant.models = mkOption {
    type = types.nullOr (types.attrsOf preset);
    default = null;
    description = "Workspace model presets keyed by model ID, written through Open WebUI's model layer by assistant.service's pre-start step (open_webui.utils.managed_models, the fork's declarative presets) and refused to admin writes; null: no step and presets stay the database's; a preset removed from a non-null set is deactivated, not deleted. A collision with a record this configuration did not create stops the unit from starting.";
  };

  config = lib.mkIf (config.homelab.assistant.enable && models != null) {
    systemd.services.assistant = {
      environment.OPEN_WEBUI_MANAGED_MODELS = "${pkgs.writeText "assistant-models.json" (
        builtins.toJSON models
      )}";
      serviceConfig = {
        ExecStartPre = "${pkgs.coreutils}/bin/env FROM_INIT_PY=true FRONTEND_BUILD_DIR=${pkgs.openWebui.frontend}/share/open-webui ${python.interpreter} -m open_webui.utils.managed_models apply";
        TimeoutStartSec = "15min";
      };
    };

    assertions = [
      {
        assertion = lib.all (id: lib.hasPrefix "homelab-" id && !models.${id}.adopt) (lib.attrNames models);
        message = "modules/homelab/assistant-models.nix: a declared preset ID lacks the homelab- prefix or sets adopt (${toString (lib.attrNames models)}); an ID an admin or user may already hold would stop assistant.service or take over their record.";
      }
    ];
  };
}
