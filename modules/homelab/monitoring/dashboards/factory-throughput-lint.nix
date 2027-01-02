{ lib, alertNames }:
dashboard:
let
  panelsOf = ps: lib.concatMap (p: [ p ] ++ panelsOf (p.panels or [ ])) ps;
  drawn = lib.filter (
    p:
    !lib.elem (p.type or "") [
      "row"
      "text"
    ]
  ) (panelsOf dashboard.panels);
  named =
    text:
    lib.unique (map lib.head (lib.filter lib.isList (builtins.split "(Factory[A-Z][A-Za-z]+)" text)));
  legends = p: map (t: t.legendFormat or "") (p.targets or [ ]);
  lines =
    p:
    lib.filter (s: s.value or null != null) (p.fieldConfig.defaults.thresholds.steps or [ ]) != [ ]
    || lib.any (l: lib.hasPrefix "Alert: " l || lib.hasPrefix "Limit: " l) (legends p);
  problems =
    p:
    let
      where = "${dashboard.uid}: ${p.title}";
      description = p.description or "";
    in
    lib.optional (
      !lines p && !lib.hasInfix "no alert" description
    ) "${where}: no limit line and no \"no alert\" in its description"
    ++ map (n: "${where}: its description names ${n}, which no factory rule defines") (
      lib.filter (n: !lib.elem n alertNames) (named description)
    )
    ++ map (n: "${where}: its line for ${n} is not named in its description") (
      lib.filter (n: !lib.elem n (named description)) (
        lib.concatMap named (lib.filter (lib.hasPrefix "Alert: ") (legends p))
      )
    );
in
lib.concatMap problems drawn
