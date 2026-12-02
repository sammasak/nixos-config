{
  inputs.target.url = "path:/dev/null";
  outputs =
    { target, ... }:
    let
      shard = builtins.fromJSON (builtins.readFile ./shard.json);
      checks = target.outputs.checks or { };
    in
    if shard == null then
      removeAttrs target.outputs [ "checks" ]
    else if shard == "list" then
      { checks = builtins.mapAttrs (_: builtins.attrNames) checks; }
    else
      { checks.${shard.system}.${shard.name} = checks.${shard.system}.${shard.name}; };
}
