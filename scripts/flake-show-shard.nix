{
  inputs.target.url = "path:/dev/null";
  outputs =
    { target, ... }:
    let
      shard = builtins.fromJSON (builtins.readFile ./shard.json);
    in
    if shard == null then
      removeAttrs target.outputs [ "checks" ]
    else
      { checks.${shard.system}.${shard.name} = target.outputs.checks.${shard.system}.${shard.name}; };
}
