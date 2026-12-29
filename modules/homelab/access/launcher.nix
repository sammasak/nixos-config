{
  lib,
  linkFarm,
  writeText,
}:
{
  table,
  domain,
  sites,
}:
let
  inherit (lib)
    attrValues
    concatMap
    concatMapStrings
    elem
    escapeXML
    filter
    genAttrs
    head
    mapAttrsToList
    sort
    unique
    ;
  matrix = import ./matrix.nix lib;
  rows = matrix.rows table;
  groups = sort lib.lessThan (unique (matrix.declaredGroups table));
  typeOf = g: head (head (filter (c: elem g c.groups) (attrValues table.classes))).userTypes;
  cardsOf =
    g:
    sort lib.lessThan (
      unique (
        concatMap (
          network:
          matrix.cards table {
            kind = "human";
            type = typeOf g;
            groups = [ g ];
            inherit network;
          }
        ) table.networks
      )
    );
  url =
    n:
    let
      inherit (rows.${n}.launcher) path;
    in
    if !elem n sites || builtins.match "[a-z0-9-]+" n == null then
      throw "launcher: ${n} is not a fleet site"
    else if builtins.match "[a-z0-9-]+(\\.[a-z0-9-]+)+" domain == null then
      throw "launcher: ${domain} is not a plain domain"
    else if builtins.match "/[A-Za-z0-9._~/-]*" path == null then
      throw "launcher: ${n}: path ${path} is not a plain absolute path"
    else
      "https://${n}.${domain}${path}";
  card =
    n:
    let
      l = rows.${n}.launcher;
    in
    ''<li><a href="${escapeXML (url n)}"><strong>${escapeXML l.name}</strong><span>${escapeXML l.description}</span></a></li>'';
  style = "body{margin:0;font:1rem/1.4 system-ui,sans-serif;background:#f6f6f4;color:#1b1b1b}main{max-width:32rem;margin:0 auto;padding:1rem}h1{font-size:1.5rem}ul{list-style:none;margin:0;padding:0}li{margin:0 0 .75rem}li a{display:block;padding:1rem;border-radius:.75rem;background:#fff;color:inherit;text-decoration:none;border:1px solid #d0d0cc;overflow-wrap:anywhere}li a:focus,li a:hover{border-color:#1b1b1b}strong,span{display:block}span{color:#4a4a4a;margin-top:.25rem}footer{margin-top:2rem;color:#4a4a4a}footer a{color:#1b1b1b}";
  page =
    g:
    let
      cards = cardsOf g;
    in
    ''
      <!doctype html>
      <html lang="en">
      <head>
      <meta charset="utf-8">
      <meta name="viewport" content="width=device-width, initial-scale=1">
      <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
      <meta name="referrer" content="no-referrer">
      <title>Home</title>
      <style>${style}</style>
      </head>
      <body>
      <main>
      <h1>Home</h1>
      ${
        if cards == [ ] then
          "<p>No apps are open to you yet.</p>"
        else
          "<ul>${concatMapStrings card cards}</ul>"
      }
      <footer><p><a href="/outpost.goauthentik.io/sign_out">Sign out</a> ends your home sign-in on this device for every site behind it. An app with its own sign-in can keep you signed in until you sign out inside it.</p></footer>
      </main>
      </body>
      </html>
    '';
  pages = genAttrs groups page;
in
{
  inherit pages;
  cards = genAttrs groups cardsOf;
  out = linkFarm "launcher-pages" (
    mapAttrsToList (g: html: {
      name = "${g}/index.html";
      path = writeText "launcher-${g}.html" html;
    }) pages
  );
}
